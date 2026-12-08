#!/usr/bin/env python3
"""Digital Landfill: YouTube 수집 스크립트 (표준 라이브러리만 사용)

사용법 (index.html이 있는 폴더에서):
  실행하면 API 키를 물어봅니다. 붙여 넣고 엔터.
  python3 collect.py check            # 검색어별 결과 수만 확인 (다운로드 없음)
  python3 collect.py collect          # 메타데이터 + 썸네일 수집 → data.json, images/, review.csv
  python3 collect.py collect --pages 3   # 검색어당 최대 150개까지 (기본 2페이지 = 100개)
  python3 collect.py apply            # review.csv에서 고친 keep/type을 data.json에 반영

따라하기(챌린지·커버 등, type=participation)는 지금은 다루지 않으므로 keep=n으로 표시됩니다.
제목 단어로만 추정하니 review.csv에서 확인하세요. 나중에 쓸 때를 위해 data.json에는 남겨 둡니다.

API 단위(쿼터): 검색 1페이지 = 100단위, 상세 정보 50개 = 1단위. 하루 기본 한도는 10,000단위.
  check: 검색어 수 × 100 / collect --pages 2: 검색어 수 × 200 + 약간
영상 파일은 받지 않습니다. 썸네일과 공개 메타데이터만 저장합니다.
"""
import csv
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = os.path.join(HERE, "cases.json")
DATA = os.path.join(HERE, "data.json")
REVIEW = os.path.join(HERE, "review.csv")
IMAGES = os.path.join(HERE, "images")
API = "https://www.googleapis.com/youtube/v3/"

CREDIT_WORDS = ["출처", "원본", "원작", "credit", "cr.", "cr:", "source", "via @", "original video",
                "出典", "引用", "元動画", "転載許可", "©"]
SENSATIONAL = ["충격", "소름", "경악", "결국", "실화", "눈물", "오열", "난리", "레전드", "근황",
               "shocking", "heartbreaking", "you won't believe", "insane", "omg", "crying",
               "衝撃", "号泣", "感動", "ヤバい", "まさか"]
# 원본 화면을 다시 쓰지 않고 새로 찍거나 그린 따라하기(참여). 지금은 다루지 않으므로 keep=n으로 둔다.
PARTICIPATION = ["챌린지", "challenge", "커버", "cover", "따라하기", "따라해", "패러디", "parody",
                 "踊ってみた", "やってみた", "歌ってみた", "描いてみた", "dance practice", "#dance"]
COMPILATION = ["모음", "몰아보기", "compilation", "best of", "まとめ", "総集編"]


_KEY = None


def key():
    """환경변수가 없으면 실행할 때 한 번 물어본다. 키는 파일로 저장하지 않는다."""
    global _KEY
    if _KEY:
        return _KEY
    k = os.environ.get("YT_API_KEY", "").strip()
    if not k:
        k = input("\nAPI 키를 붙여 넣고 엔터를 누르세요 (AIza로 시작): ").strip().strip('"').strip("'")
        if k.startswith("export"):
            k = k.split("=", 1)[-1].strip()
    if not k.startswith("AIza"):
        sys.exit("키 형식이 아닙니다. Google Cloud Credentials 화면에서 AIza로 시작하는 키를 복사해 주세요.")
    _KEY = k
    return k


def get(endpoint, **params):
    params["key"] = key()
    url = API + endpoint + "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code == 403 and "quota" in body.lower():
                sys.exit("오늘 API 한도를 다 썼습니다. 내일(태평양 시간 자정 이후) 다시 실행하세요.")
            if e.code in (400, 403):
                sys.exit(f"API 오류 {e.code}: 키가 맞는지, YouTube Data API v3가 켜져 있는지 확인하세요.\n{body[:400]}")
            time.sleep(2 * (attempt + 1))
        except urllib.error.URLError as e:
            if "CERTIFICATE" in str(e).upper():
                sys.exit("SSL 인증서 오류입니다. Mac이라면 Finder > 응용 프로그램 > Python 3.x 폴더의 "
                         "'Install Certificates.command'를 한 번 실행한 뒤 다시 시도하세요.")
            time.sleep(2 * (attempt + 1))
    sys.exit("네트워크 오류가 계속됩니다. 인터넷 연결을 확인하세요.")


def load_cases():
    with open(CASES, encoding="utf-8") as f:
        return json.load(f)["cases"]


def search(q, after, pages):
    ids, token, total = [], None, 0
    for _ in range(pages):
        p = dict(part="snippet", q=q, type="video", maxResults=50, order="relevance")
        if after:
            p["publishedAfter"] = after
        if token:
            p["pageToken"] = token
        res = get("search", **p)
        total = res.get("pageInfo", {}).get("totalResults", total)
        ids += [it["id"]["videoId"] for it in res.get("items", []) if it.get("id", {}).get("videoId")]
        token = res.get("nextPageToken")
        if not token:
            break
    return ids, total


def details(ids):
    out = []
    for i in range(0, len(ids), 50):
        res = get("videos", part="snippet,contentDetails,statistics,status", id=",".join(ids[i:i + 50]))
        out += res.get("items", [])
    return out


def seconds(iso):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def lang(text):
    hangul = len(re.findall(r"[가-힣]", text))
    kana = len(re.findall(r"[぀-ヿ]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if hangul >= max(kana, 1) and hangul * 2 >= latin:
        return "KR"
    if kana >= 1 and kana * 2 >= latin:
        return "JP"
    return "EN" if latin else "ETC"


def has_any(text, words):
    t = text.lower()
    return any(w.lower() in t for w in words)


def thumb(v, case_id):
    th = v["snippet"].get("thumbnails", {})
    for size in ("maxres", "standard", "high", "medium", "default"):
        if size in th:
            url = th[size]["url"]
            break
    else:
        return ""
    folder = os.path.join(IMAGES, case_id)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, v["id"] + ".jpg")
    if not os.path.exists(path):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as r, open(path, "wb") as f:
                f.write(r.read())
        except Exception:
            return ""
    return f"images/{case_id}/{v['id']}.jpg"


def classify(case, videos):
    """원본 1개를 정하고 나머지를 공식/출처 밝힘/출처 없음으로 나눈다. 모두 추정이다."""
    videos.sort(key=lambda v: v["snippet"]["publishedAt"])
    names = [n.lower() for n in case.get("original_channel", []) if n]
    is_official = lambda v: any(n in v["snippet"]["channelTitle"].lower() for n in names)
    orig = None
    if case.get("original_video_id"):
        orig = next((v for v in videos if v["id"] == case["original_video_id"]), None)
    if not orig:
        orig = next((v for v in videos if is_official(v)), None) or (videos[0] if videos else None)
    if not orig:
        return []
    orig_lang = lang(orig["snippet"]["title"])
    items, prev = [], None
    for order, v in enumerate(videos):
        sn = v["snippet"]
        text = sn["title"] + "\n" + sn.get("description", "")
        if v is orig:
            kind = "original"
        elif is_official(v):
            kind = "official"
        elif has_any(sn["title"], PARTICIPATION):
            kind = "participation"
        elif has_any(text, CREDIT_WORDS + names) or orig["id"] in text:
            kind = "credited"
        else:
            kind = "uncredited"
        l = lang(sn["title"])
        labels = []
        if kind not in ("original", "official", "participation"):
            if l != orig_lang:
                labels.append(f"{orig_lang}→{l}")
            if has_any(sn["title"], SENSATIONAL) or sn["title"].count("!") + sn["title"].count("?") >= 3:
                labels.append("제목 자극적으로 변경")
            if has_any(text, COMPILATION):
                labels.append("모음 편집")
            if kind == "uncredited":
                labels.append("출처 없음")
        dur = seconds(v.get("contentDetails", {}).get("duration"))
        st = v.get("statistics", {})
        items.append({
            "id": v["id"],
            "case": case["id"],
            "order": order,
            "parent": prev,                      # 업로드 날짜순 직전 영상 (추정 관계)
            "type": kind,
            "labels": labels,
            "lang": l,
            "format": "short" if 0 < dur <= 180 else "long",
            "title": sn["title"],
            "channel": sn["channelTitle"],
            "publishedAt": sn["publishedAt"],
            "views": int(st.get("viewCount", 0)),
            "likes": int(st.get("likeCount", 0)) if "likeCount" in st else None,
            "duration": dur,
            "thumb": thumb(v, case["id"]),
            "url": f"https://www.youtube.com/watch?v={v['id']}",
            "keep": kind != "participation",
        })
        prev = v["id"]
    return items


def cmd_check():
    for case in load_cases():
        print(f"\n[{case['id']}] {case['label']}")
        for q in case["queries"]:
            ids, total = search(q, case.get("published_after"), 1)
            print(f"  {q:<32} 첫 페이지 {len(ids):>2}개 / 추정 전체 {total:,}")


def cmd_collect(pages):
    all_items = []
    for case in load_cases():
        print(f"\n[{case['id']}] 검색 중...")
        ids, seen = [], set()
        for q in case["queries"]:
            found, _ = search(q, case.get("published_after"), pages)
            new = [i for i in found if i not in seen]
            seen.update(new)
            ids += new
            print(f"  {q:<32} +{len(new)}")
        if case.get("original_video_id") and case["original_video_id"] not in seen:
            ids.insert(0, case["original_video_id"])
        print(f"  상세 정보와 썸네일 받는 중 ({len(ids)}개)...")
        items = classify(case, details(ids))
        counts = {k: sum(i["type"] == k for i in items) for k in ("original", "official", "credited", "uncredited", "participation")}
        print(f"  완료: {counts}")
        all_items += items
    write(all_items)
    with open(REVIEW, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["keep", "type", "case", "publishedAt", "channel", "title", "labels", "url", "id"])
        for i in all_items:
            w.writerow(["y" if i["keep"] else "n", i["type"], i["case"], i["publishedAt"][:10], i["channel"], i["title"],
                        " · ".join(i["labels"]), i["url"], i["id"]])
    print(f"\n저장: data.json ({len(all_items)}개), images/, review.csv")
    print("review.csv를 엑셀/넘버스로 열어 관계없는 영상은 keep을 n으로, 유형이 틀리면 type을 고친 뒤 "
          "'python3 collect.py apply'를 실행하세요.")


def cmd_apply():
    with open(DATA, encoding="utf-8") as f:
        items = json.load(f)["items"]
    with open(REVIEW, encoding="utf-8-sig") as f:
        rows = {r["id"]: r for r in csv.DictReader(f)}
    for i in items:
        r = rows.get(i["id"])
        if r:
            i["keep"] = r["keep"].strip().lower() not in ("n", "no", "x", "0")
            if r["type"].strip() in ("original", "official", "credited", "uncredited", "participation"):
                i["type"] = r["type"].strip()
    # 남긴 영상끼리 날짜순 관계를 다시 잇는다
    for case in {i["case"] for i in items}:
        prev = None
        for i in sorted((x for x in items if x["case"] == case and x["keep"]), key=lambda x: x["publishedAt"]):
            i["parent"] = prev
            prev = i["id"]
    write(items)
    print(f"반영 완료: 남긴 영상 {sum(i['keep'] for i in items)}개 / 전체 {len(items)}개")


def write(items):
    cases = load_cases()
    out = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "YouTube 공개 메타데이터 기준. 원본·출처 여부와 복제 관계는 업로드 날짜와 설명란으로 추정한 것이며 사실 판정이 아님.",
        "cases": [{"id": c["id"], "label": c["label"],
                   "count": sum(i["case"] == c["id"] and i["keep"] for i in items)} for c in cases],
        "items": items,
    }
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args or args[0] not in ("check", "collect", "apply"):
        sys.exit(__doc__)
    if args[0] == "check":
        cmd_check()
    elif args[0] == "collect":
        pages = int(args[args.index("--pages") + 1]) if "--pages" in args else 2
        cmd_collect(pages)
    else:
        cmd_apply()
