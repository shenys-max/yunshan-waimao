#!/usr/bin/env python3
"""从世界银行 WITS TRAINS 接口拉各国最惠国关税（HS6），写入 data/tariff/。

用法：
  python3 tools/fetch_tariff.py                 # 拉全部国家
  python3 tools/fetch_tariff.py --only 840 276  # 只拉指定国家（M49 码）
  python3 tools/fetch_tariff.py --force         # 已有文件也重新拉
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "data", "tariff")
INDEX = os.path.join(ROOT, "data", "tariff_index.json")

API = (
    "https://wits.worldbank.org/API/V1/SDMX/V21/datasource/TRN"
    "/reporter/{rep}/partner/000/product/all/year/{year}/datatype/reported"
)
YEARS = (2024, 2023, 2022, 2021, 2020)
UA = {"User-Agent": "Mozilla/5.0"}

SERIES_RE = re.compile(r'<Series[^>]*PRODUCTCODE="([0-9]+)"[^>]*>(.*?)</Series>', re.S)
OBS_TAG_RE = re.compile(r"<Obs[^>]*>")


def http_get(url, timeout=30):
    for attempt in range(2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 404):
                return e.code, ""
            time.sleep(2 + attempt * 2)
        except Exception:
            time.sleep(2 + attempt * 2)
    return 0, ""


def parse_rates(xml):
    """返回 {hs6: mfn_rate}。只取 TARIFFTYPE=MFN 的观测。"""
    rates = {}
    for m in SERIES_RE.finditer(xml):
        hs = m.group(1)
        if len(hs) != 6:
            continue
        body = m.group(2)
        tag = OBS_TAG_RE.search(body)
        if not tag:
            continue
        t = tag.group(0)
        if 'TARIFFTYPE="MFN"' not in t:
            continue
        v = re.search(r'OBS_VALUE="([^"]+)"', t)
        if not v:
            continue
        try:
            rates[hs] = round(float(v.group(1)), 2)
        except ValueError:
            pass
    return rates


def fetch_country(rep, force=False):
    path = os.path.join(OUT_DIR, f"{rep}.json")
    if not force and os.path.exists(path):
        try:
            old = json.load(open(path, encoding="utf-8"))
            if len(old.get("rates") or {}) > 100:
                return rep, old.get("year"), len(old["rates"]), "skip"
        except Exception:
            pass
    rep3 = f"{int(rep):03d}"
    for year in YEARS:
        status, xml = http_get(API.format(rep=rep3, year=year))
        if status != 200 or "<Series" not in xml:
            continue
        rates = parse_rates(xml)
        if len(rates) < 100:
            continue
        return rep, year, len(rates), rates
    return rep, None, 0, None


def load_reporters():
    path = os.path.join(ROOT, "tools", "reporters.json")
    # [{code: M49 数字码, iso2, en, cn}]，由 pycountry + i18n-iso-countries 生成
    return json.load(open(path, encoding="utf-8"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", type=int)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    reporters = load_reporters()
    if args.only:
        wanted = set(args.only)
        reporters = [x for x in reporters if x["code"] in wanted]

    union_path = os.path.join(ROOT, "tools", "wits_reporters.json")
    if os.path.exists(union_path) and not args.only:
        union = set(json.load(open(union_path)))
        reporters = [x for x in reporters if x["code"] in union]

    def work(rec):
        rep = rec["code"]
        try:
            _, year, count, res = fetch_country(rep, args.force)
            if res and res != "skip":
                obj = {
                    "code": rep,
                    "iso2": rec.get("iso2") or "",
                    "cn": rec.get("cn") or rec.get("en") or "",
                    "en": rec.get("en") or "",
                    "year": year,
                    "rates": res,
                }
                tmp = os.path.join(OUT_DIR, f"{rep}.json.tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(tmp, os.path.join(OUT_DIR, f"{rep}.json"))
            return rep, year, count, ("ok" if res else "fail")
        except Exception as e:  # noqa: BLE001
            return rep, None, 0, f"err:{e}"

    results = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(work, rec) for rec in reporters]
        for i, fut in enumerate(as_completed(futs), 1):
            out = fut.result()
            results.append(out)
            print(f"[{i}/{len(reporters)}] {out}", flush=True)

    # 汇总索引（读目录里所有成功的国家文件）
    idx = []
    for name in os.listdir(OUT_DIR):
        if not name.endswith(".json"):
            continue
        try:
            o = json.load(open(os.path.join(OUT_DIR, name), encoding="utf-8"))
        except Exception:
            continue
        idx.append(
            {
                "code": o["code"],
                "iso2": o.get("iso2", ""),
                "cn": o.get("cn", ""),
                "en": o.get("en", ""),
                "year": o.get("year"),
                "count": len(o.get("rates") or {}),
            }
        )
    idx.sort(key=lambda x: x["code"])
    with open(INDEX, "w", encoding="utf-8") as f:
        json.dump(idx, f, ensure_ascii=False, separators=(",", ":"))
    ok = sum(1 for r in results if r[3] in ("ok", "skip"))
    print(f"done: {ok}/{len(results)} countries, index {len(idx)}", flush=True)


if __name__ == "__main__":
    main()
