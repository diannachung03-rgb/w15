#!/usr/bin/env python3
"""Digital Landfill: 넓게 모으기 v2 (여러 종류의 원본과 그 복제본을 자동으로 찾는다)

collect.py가 고른 몇 개 사례를 깊게 파는 용도라면, 이건 MAIN 피드·2D·3D에 쓸 사례를
넓게 모으는 용도입니다. 사례 하나 = 2D 화면 하나(원본 + 복제본). 자동 추정이라 오차가 있습니다.

사용법 (collect.py와 같은 폴더에서):
  python3 discover.py --fresh         # 이전 결과를 지우고 새로 시작
  python3 discover.py                 # 이전 결과에 이어서 사례 추가 (날마다 돌리면 쌓임)
  python3 discover.py --max 30        # 원본 후보 개수 (기본 50, 1개당 약 100단위)
  python3 discover.py apply           # review_auto.csv 수정 사항을 data_auto.json에 반영

한국 영상만 (AI 생성 영상 제외):
  python3 discover.py --kr --fresh    # 한국 인기 영상에서 원본을 찾고, 한국어 복제본만 모음
  python3 discover.py --kr apply      # review_kr.csv 수정 사항을 data_kr.json에 반영
  --kr 기본값: 복제본이 없어도 원본은 남김, 제목 50% 이상 겹치면 복제본으로 봄
  바꾸려면: --min 3 (복제본 최소 개수), --match 0.6 (제목 겹침 기준)
  결과는 data_kr.json, review_kr.csv 로 따로 저장돼서 이전 결과(data_auto.json)는 그대로 남습니다.

seeds.txt (선택): 직접 본 바이럴 영상 주소를 한 줄에 하나씩 적으면 그것부터 원본 후보로 씁니다.

찾는 방법 (v2):
  1. 원본 후보: 올해 1월~한 달 전 사이에 올라와 조회수가 높은 영상을 주제별로 검색
     (오늘 뜬 인기 영상은 아직 복제본이 쌓이지 않아서 쓰지 않음)
  2. 복제본 후보: 원본 제목으로 원본 업로드 이후 다른 채널 영상을 검색
  3. 거르기: 제목이 거의 같고(글자 겹침 60% 이상) 길이 형식(숏폼/롱폼)이 같은 것만 남김
     → 제목을 번역하거나 바꾼 복제본은 놓친다. 대신 엉뚱한 영상이 섞이는 걸 줄였다.
  복제본이 5개 미만인 원본은 버립니다.

사용량: 주제 검색 약 1,600 + 원본 1개당 100. 기본 설정이면 하루 한도(10,000)의 약 70%.
결과: data_auto.json, images/auto_<영상ID>/, review_auto.csv
"""
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import collect as C

DATA = os.path.join(C.HERE, "data_auto.json")
REVIEW = os.path.join(C.HERE, "review_auto.csv")
SEEDS = os.path.join(C.HERE, "seeds.txt")

# 원본 후보를 찾을 주제. 바꾸거나 더해도 됩니다.
TOPICS = [
    "고양이 쇼츠", "강아지 쇼츠", "동물 웃긴 영상", "아이돌 직캠", "예능 레전드 장면", "밈 영상",
    "猫 おもしろ", "犬 かわいい", "動物 ハプニング", "面白い 動画",
    "funny animals", "cat video", "dog video", "viral video", "kpop fancam", "funny meme video",
]
# --kr 일 때 쓰는 한국 주제. 검색은 지역=한국, 언어=한국어로 하고 조회수 순으로 받는다.
KR_TOPICS = [
    "고양이 쇼츠", "강아지 쇼츠", "웃긴 동물", "아이돌 직캠", "예능 레전드", "웃긴 영상",
    "먹방 쇼츠", "드라마 명장면", "요리 쇼츠", "일상 쇼츠", "커뮤니티 썰", "스포츠 명장면",
]
# 제목·설명·태그에 이런 말이 있으면 AI 생성 영상으로 보고 뺀다. 유튜브의 '합성 콘텐츠' 표시가 있어도 뺀다.
AI_WORDS = ["인공지능", "ai생성", "ai 생성", "ai영상", "ai 영상", "ai로 만든", "ai 그림", "ai그림", "생성형",
            "sora", "veo", "midjourney", "미드저니", "kling", "runway", "stable diffusion", "dall-e",
            "ai art", "ai generated", "ai-generated", "ai video", "ai cover", "ai 커버", "#ai"]
KR = False                      # --kr 로 켜짐
SINCE = "2026-01-01T00:00:00Z"
MIN_COPIES = 5        # 2D가 허전하지 않도록 복제본 5개 이상인 사례만 남김
TITLE_MATCH = 0.60    # 제목 글자 겹침(자카드) 기준
MIN_TITLE_LEN = 12    # 이보다 짧은 제목은 너무 흔해서 원본 후보에서 뺌


def soft_get(endpoint, **params):
    params["key"] = C.key()
    url = C.API + endpoint + "?" + urllib.parse.urlencode(params)
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        if "quota" in body.lower():
            raise QuotaOut()
        return None


class QuotaOut(Exception):
    pass


def clean(title):
    t = re.sub(r"#\S+", " ", title)
    t = re.sub(r"[^\w\s]", " ", t)            # 이모지·기호 제거 (한글·가나·한자·영문·숫자는 남음)
    return re.sub(r"\s+", " ", t).strip()


def compact(title):
    return re.sub(r"\s+", "", clean(title).lower())


def title_score(a, b):
    x, y = compact(a), compact(b)
    x = {x[i:i + 2] for i in range(len(x) - 1)}
    y = {y[i:i + 2] for i in range(len(y) - 1)}
    return len(x & y) / max(1, len(x | y))


def is_ai(v):
    if v.get("status", {}).get("containsSyntheticMedia"):
        return True
    sn = v["snippet"]
    text = " ".join([sn.get("title", ""), sn.get("description", ""), " ".join(sn.get("tags", []))]).lower()
    return any(w in text for w in AI_WORDS) or re.search(r"(?<![a-z])ai(?![a-z])", text) is not None


def ok_kr(v):
    """--kr 일 때만 거른다: 제목이 한국어이고 AI 생성이 아닌 영상."""
    return not KR or (C.lang(v["snippet"]["title"]) == "KR" and not is_ai(v))


def region():
    return dict(regionCode="KR", relevanceLanguage="ko") if KR else {}


def is_short(v):
    return 0 < C.seconds(v.get("contentDetails", {}).get("duration")) <= 180


def seed_ids():
    if not os.path.exists(SEEDS):
        return []
    ids = []
    for line in open(SEEDS, encoding="utf-8"):
        if line.strip().startswith("#"):
            continue
        m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", line) or \
            re.fullmatch(r"\s*([A-Za-z0-9_-]{11})\s*", line)
        if m and m.group(1) not in ids:
            ids.append(m.group(1))
    return ids


def topic_seeds(limit, skip):
    before = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pools = []
    for t in (KR_TOPICS if KR else TOPICS):
        res = soft_get("search", part="snippet", q=t, type="video", maxResults=50,
                       order="viewCount", publishedAfter=SINCE, publishedBefore=before, **region())
        ids = [it["id"]["videoId"] for it in (res or {}).get("items", []) if it.get("id", {}).get("videoId")]
        pools.append([v for v in (C.details(ids) if ids else []) if ok_kr(v)])
        print(f"  주제 '{t}': {len(ids)}개")
    out, seen_ids, seen_ch = [], set(skip), set()
    while len(out) < limit and any(pools):
        for pool in pools:
            while pool:
                v = pool.pop(0)
                ch = v["snippet"]["channelId"]
                if v["id"] in seen_ids or ch in seen_ch or len(compact(v["snippet"]["title"])) < MIN_TITLE_LEN:
                    continue
                seen_ids.add(v["id"])
                seen_ch.add(ch)        # 한 채널에서 하나만
                out.append(v)
                break
            if len(out) >= limit:
                break
    return out


def load():
    if os.path.exists(DATA):
        return json.load(open(DATA, encoding="utf-8"))["items"]
    return []


def run(limit, fresh):
    items = [] if fresh else load()
    known = {i["id"] for i in items}
    before_cases = len({i["case"] for i in items})
    print(f"이전 결과: 사례 {before_cases}개, 영상 {len(items)}개" + (" (새로 시작)" if fresh else ""))

    added = 0
    try:
        print("\n원본 후보 모으는 중...")
        originals = [v for v in C.details(seed_ids()) if v["id"] not in known] if seed_ids() else []
        if originals:
            print(f"  seeds.txt: {len(originals)}개")
        originals += topic_seeds(max(0, limit - len(originals)), known | {v["id"] for v in originals})
        print(f"원본 후보 {len(originals)}개\n")

        for n, orig in enumerate(originals, 1):
            sn = orig["snippet"]
            q = " ".join(clean(sn["title"]).split()[:10]) or sn["title"][:60]
            res = soft_get("search", part="snippet", q=q, type="video", maxResults=50,
                           publishedAfter=sn["publishedAt"], order="relevance", **region())
            ids = [it["id"]["videoId"] for it in (res or {}).get("items", [])
                   if it.get("id", {}).get("videoId") and it["snippet"]["channelId"] != sn["channelId"]
                   and it["id"]["videoId"] not in known]
            copies = []
            for v in (C.details(ids) if ids else []):
                ts = title_score(sn["title"], v["snippet"]["title"])
                if ts >= TITLE_MATCH and is_short(v) == is_short(orig) and ok_kr(v):
                    v["_match"] = f"제목 {ts:.0%}"
                    copies.append(v)
            short = sn["title"][:40]
            if len(copies) < MIN_COPIES:
                print(f"[{n}/{len(originals)}] 버림 (복제본 {len(copies)}개) {short}")
                continue
            case = {"id": "auto_" + orig["id"], "label": sn["title"], "original_video_id": orig["id"],
                    "original_channel": [sn["channelTitle"]]}
            match = {v["id"]: v["_match"] for v in copies}
            new = C.classify(case, [orig] + copies)
            for it in new:
                it["depth"] = "auto"
                it["match"] = match.get(it["id"], "원본")
                known.add(it["id"])
            items += new
            added += 1
            print(f"[{n}/{len(originals)}] 남김 (복제본 {len(copies)}개) {short}")
    except QuotaOut:
        print("\n오늘 API 한도를 다 썼습니다. 여기까지 찾은 것만 저장합니다. 내일 이어서 실행하세요.")
    except KeyboardInterrupt:
        print("\n중단했습니다. 여기까지 찾은 것만 저장합니다.")

    write(items)
    write_review(items)
    total_cases = len({i["case"] for i in items})
    print(f"\n완료: 이번에 사례 {added}개 추가 → 전체 사례 {total_cases}개, 영상 {len(items)}개")
    print(f"{os.path.basename(REVIEW)}를 훑어서 엉뚱한 것만 keep을 n으로 바꾸고 "
          f"'python3 discover.py{' --kr' if KR else ''} apply'를 실행하세요.")


def write_review(items):
    with open(REVIEW, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["keep", "type", "case", "match", "publishedAt", "channel", "title", "labels", "url", "id"])
        for i in items:
            w.writerow(["y" if i["keep"] else "n", i["type"], i["case"], i.get("match", ""),
                        i["publishedAt"][:10], i["channel"], i["title"], " · ".join(i["labels"]), i["url"], i["id"]])


def write(items):
    cases = {}
    for i in items:
        c = cases.setdefault(i["case"], {"id": i["case"], "label": "", "count": 0})
        c["count"] += i["keep"]
        if i["type"] == "original":
            c["label"] = i["title"]
    out = {
        "note": "자동 탐색 결과. 유튜브 안에서의 최초 업로드를 원본으로, 거의 같은 제목을 복제본으로 추정함. 사실 판정 아님.",
        "cases": list(cases.values()),
        "items": items,
    }
    with open(DATA, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


def apply():
    items = load()
    rows = {r["id"]: r for r in csv.DictReader(open(REVIEW, encoding="utf-8-sig"))}
    for i in items:
        r = rows.get(i["id"])
        if r:
            i["keep"] = r["keep"].strip().lower() not in ("n", "no", "x", "0")
            if r["type"].strip() in ("original", "official", "credited", "uncredited", "participation"):
                i["type"] = r["type"].strip()
    for case in {i["case"] for i in items}:
        prev = None
        for i in sorted((x for x in items if x["case"] == case and x["keep"]), key=lambda x: x["publishedAt"]):
            i["parent"] = prev
            prev = i["id"]
    write(items)
    print(f"반영 완료: 남긴 영상 {sum(i['keep'] for i in items)}개 / 전체 {len(items)}개")


if __name__ == "__main__":
    args = sys.argv[1:]
    if "--kr" in args:
        args.remove("--kr")
        KR = True
        DATA = os.path.join(C.HERE, "data_kr.json")
        REVIEW = os.path.join(C.HERE, "review_kr.csv")
        MIN_COPIES = 0          # 복제본이 없는 원본도 피드용 게시물로 남김
        TITLE_MATCH = 0.50      # 제목을 조금 바꿔 올리는 경우가 많아서 기준을 낮춤
    if "--min" in args:
        MIN_COPIES = int(args[args.index("--min") + 1])
    if "--match" in args:
        TITLE_MATCH = float(args[args.index("--match") + 1])
    if args and args[0] == "apply":
        apply()
    elif args and args[0] in ("-h", "--help", "help"):
        print(__doc__)
    else:
        limit = int(args[args.index("--max") + 1]) if "--max" in args else 50
        run(limit, "--fresh" in args)
