import json
import os
import re
import time
import requests
from bs4 import BeautifulSoup
from google import genai

# 監視対象URL（新着順 SORT=19 を付与）
TARGET_URLS = [
    "https://www.carsensor.net/usedcar/kansai/index.html?SLST=MT&OPTCD=REP0&PMAX=500000&NOTKEI=1&SORT=19"
]

SEEN_FILE = "seen_cars.json"
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

client = genai.Client(api_key=GEMINI_API_KEY)


def load_seen():
    if os.path.exists(SEEN_FILE):
        with open(SEEN_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()


def save_seen(seen_set):
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(sorted(list(seen_set)), f, ensure_ascii=False, indent=2)


def fetch_carsensor_listings(url):
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    }
    res = requests.get(url, headers=headers, timeout=20)
    res.raise_for_status()
    soup = BeautifulSoup(res.text, "html.parser")

    cars = []
    # 車両詳細ページへのリンク（/usedcar/detail/）を起点にカード情報を抽出
    seen_in_page = set()
    for a in soup.find_all("a", href=re.compile(r"/usedcar/detail/[A-Z0-9]+/index\.html")):
        href = a.get("href", "").split("?")[0]
        full_url = f"https://www.carsensor.net{href}" if href.startswith("/") else href
        if full_url in seen_in_page:
            continue

        # 親要素を辿って車両ブロック全体のテキストを取得
        card = a
        for _ in range(6):
            if card.parent and len(card.parent.get_text(strip=True)) < 1500:
                card = card.parent
            else:
                break

        raw_text = re.sub(r"\s+", " ", card.get_text(" ", strip=True))
        if len(raw_text) > 80:
            seen_in_page.add(full_url)
            cars.append({"url": full_url, "raw_text": raw_text[:1000]})

    return cars


def evaluate_with_gemini(car):
    prompt = f"""
あなたは中古車購入の専門アドバイザーです。以下の新着中古車情報を分析し、購入候補としておすすめできるか判定してください。

【購入者の希望条件】
- 居住地：京都・大阪エリア（他府県登録の場合は県外登録費2〜3万円が上乗せされる前提で予算50万円前後か判断）
- 用途：5MT/6MTのコンパクトカー（デミオ1.5スポルト/15C、スイフト、フィットRS等を好む）。年1.1万〜2.0万km走行、16か月〜3年所有。
- 避けたい地雷：保証なし・車検整備なしの現状渡し、15万km超のディーゼル、錆・腐食あり。

【車両データ】
URL: {car['url']}
掲載テキスト: {car['raw_text']}

以下のJSON形式のみで出力してください（Markdown記号不要）：
{{
  "notify": true または false（明らかな地雷・予算大幅超過ならfalse）,
  "score": 1〜5の整数（5が最高）,
  "title": "車種・グレード・年式・走行距離・支払総額の要約",
  "reason": "おすすめポイントと注意点（保証・車検・県外費用の見込みなど100文字以内）"
}}
"""
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
    )
    text = response.text.strip()
    text = re.sub(r"^```json\s*|\s*```$", "", text)
    return json.loads(text)


def send_discord(car, result):
    stars = "★" * result["score"] + "☆" * (5 - result["score"])
    message = (
        f"**【新着MT車発見】評価: {stars}**\n"
        f"**{result['title']}**\n"
        f"📝 {result['reason']}\n"
        f"🔗 {car['url']}"
    )
    requests.post(DISCORD_WEBHOOK_URL, json={"content": message}, timeout=10)


def main():
    seen = load_seen()
    updated = False

    for url in TARGET_URLS:
        cars = fetch_carsensor_listings(url)
        for car in cars:
            if car["url"] in seen:
                continue

            seen.add(car["url"])
            updated = True
            time.sleep(3)  # APIレート制限・負荷対策

            try:
                result = evaluate_with_gemini(car)
                if result.get("notify"):
                    send_discord(car, result)
            except Exception as e:
                print(f"Error evaluating {car['url']}: {e}")

        time.sleep(5)  # サイトへのアクセス間隔

    if updated:
        save_seen(seen)


if __name__ == "__main__":
    main()
