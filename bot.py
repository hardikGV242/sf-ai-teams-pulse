import datetime
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def clean_text(raw_html, max_len=260):
    text = re.sub(r"<[^>]+>", " ", raw_html or "")
    text = html.unescape(text)
    text = re.sub(r"\s+", " ", text).strip()
    return (text[: max_len - 3] + "...") if len(text) > max_len else text


def fetch_rss(source):
    items = []
    try:
        req = urllib.request.Request(source["url"], headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)

        for elem in root.iter():
            tag = elem.tag.split("}")[-1]
            if tag in ("item", "entry"):
                title, link, summary = "", "", ""
                for child in elem:
                    ctag = child.tag.split("}")[-1]
                    if ctag == "title" and child.text:
                        title = clean_text(child.text, 150)
                    elif ctag == "link":
                        link = child.attrib.get("href") or (child.text or "").strip()
                    elif ctag in ("description", "summary", "content") and not summary:
                        summary = clean_text(child.text, 280)
                if title and link:
                    items.append({
                        "source": source["name"],
                        "title": title,
                        "link": link,
                        "snippet": summary or title
                    })
    except Exception as e:
        print(f"[WARN] Failed fetching {source['name']}: {e}")
    return items[:10]


def fetch_hn_ai():
    items = []
    try:
        url = "https://hn.algolia.com/api/v1/search?tags=story&query=AI%20OR%20LLM%20OR%20Gemini%20OR%20Claude&hitsPerPage=10"
        req = urllib.request.Request(url, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for hit in data.get("hits", []):
            if hit.get("url") and hit.get("title"):
                items.append({
                    "source": "Hacker News",
                    "title": clean_text(hit["title"], 150),
                    "link": hit["url"],
                    "snippet": f"Trending tech story ({hit.get('points', 0)} points on Hacker News)."
                })
    except Exception as e:
        print(f"[WARN] Failed fetching Hacker News: {e}")
    return items


def curate_with_gemini(candidates, model, api_key, max_stories, is_friday, weekly_titles):
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    numbered_feed = "\n".join(
        f"[{idx}] ({c['source']}) {c['title']} — {c['snippet']}"
        for idx, c in enumerate(candidates)
    )

    friday_instruction = (
        f"Since today is Friday, also generate 3 short multiple-choice quiz questions in 'friday_quiz' "
        f"based on this week's posted headlines: {json.dumps(weekly_titles[-15:])}. "
        f"Format 'options' as 'A) ... | B) ... | C) ...' and give the correct option + 1-sentence reason in 'answer_explanation'."
        if is_friday and weekly_titles
        else "Return an empty array [] for 'friday_quiz'."
    )

    prompt = (
        "You are a Principal Salesforce Architect curating a 3-minute daily Teams digest for a Salesforce consulting team.\n"
        f"Select up to {max_stories} of the most important, non-duplicate updates from the candidate list below.\n"
        "Prioritize: Salesforce releases, Apex, Flow, LWC, Agentforce, Data Cloud, security/API changes, and major enterprise AI news.\n"
        "Skip generic PR fluff or duplicate coverage of the same story.\n"
        "For each selected item:\n"
        "- 'id': exact integer ID from the candidate list\n"
        "- 'category': short uppercase tag like 'SF RELEASE', 'DEV / FLOW', 'AGENTFORCE', or 'AI RADAR'\n"
        "- 'headline': crisp, accurate headline\n"
        "- 'summary': 1-2 factual sentences explaining what changed\n"
        "- 'client_impact': 1 actionable sentence explaining how this affects client Salesforce orgs or delivery\n"
        "Also write 'engagement_hook': one short, punchy question to spark team replies in the Teams thread.\n"
        f"{friday_instruction}\n\n"
        f"CANDIDATE ARTICLES:\n{numbered_feed}"
    )

    response_schema = {
        "type": "OBJECT",
        "properties": {
            "stories": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "id": {"type": "INTEGER"},
                        "category": {"type": "STRING"},
                        "headline": {"type": "STRING"},
                        "summary": {"type": "STRING"},
                        "client_impact": {"type": "STRING"}
                    },
                    "required": ["id", "category", "headline", "summary", "client_impact"]
                }
            },
            "engagement_hook": {"type": "STRING"},
            "friday_quiz": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "question": {"type": "STRING"},
                        "options": {"type": "STRING"},
                        "answer_explanation": {"type": "STRING"}
                    },
                    "required": ["question", "options", "answer_explanation"]
                }
            }
        },
        "required": ["stories", "engagement_hook", "friday_quiz"]
    }

    payload = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.2,
            "responseMimeType": "application/json",
            "responseSchema": response_schema
        }
    }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key
        },
        method="POST"
    )

    with urllib.request.urlopen(req, timeout=30) as resp:
        raw = json.loads(resp.read().decode("utf-8"))

    text_out = raw["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(text_out)


def build_story_container(story, original):
    color = "Good" if "AI" in story["category"].upper() else "Accent"
    return {
        "type": "Container",
        "separator": True,
        "spacing": "Medium",
        "items": [
            {
                "type": "TextBlock",
                "text": f"[{story['category']}] {story['headline']}",
                "wrap": True,
                "weight": "Bolder",
                "color": color
            },
            {
                "type": "TextBlock",
                "text": story["summary"],
                "wrap": True,
                "spacing": "Small"
            },
            {
                "type": "TextBlock",
                "text": f"**Client Impact:** {story['client_impact']}",
                "wrap": True,
                "spacing": "Small",
                "isSubtle": True
            },
            {
                "type": "ActionSet",
                "spacing": "Small",
                "actions": [
                    {
                        "type": "Action.OpenUrl",
                        "title": f"Read on {original['source']}",
                        "url": original["link"]
                    }
                ]
            }
        ]
    }


def main():
    webhook_url = os.environ.get("TEAMS_WEBHOOK_URL")
    gemini_key = os.environ.get("GEMINI_API_KEY")
    if not webhook_url:
        raise RuntimeError("TEAMS_WEBHOOK_URL secret is missing.")
    if not gemini_key:
        raise RuntimeError("GEMINI_API_KEY secret is missing.")

    config = load_json("config.json", {})
    history = load_json("history.json", {"posted_items": []})
    seen_urls = {item["url"] for item in history.get("posted_items", [])}

    pool = []
    for feed in config.get("sf_feeds", []) + config.get("ai_feeds", []):
        pool.extend(fetch_rss(feed))
    if config.get("use_hackernews_ai", True):
        pool.extend(fetch_hn_ai())

    candidates = []
    batch_urls = set()
    for item in pool:
        if item["link"] not in seen_urls and item["link"] not in batch_urls:
            batch_urls.add(item["link"])
            candidates.append(item)

    if not candidates:
        print("No unseen articles available today.")
        return

    candidates = candidates[:35]
    ist_now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    day_name = ist_now.strftime("%A")
    date_str = ist_now.strftime("%d %b %Y")
    is_friday = (day_name == "Friday")

    weekly_titles = [item["title"] for item in history.get("posted_items", [])]
    curated = curate_with_gemini(
        candidates=candidates,
        model=config.get("gemini_model", "gemini-3.5-flash-lite"),
        api_key=gemini_key,
        max_stories=config.get("max_stories", 4),
        is_friday=is_friday,
        weekly_titles=weekly_titles
    )

    body = [
        {
            "type": "TextBlock",
            "text": config.get("newsletter_title", "⚡ SF & AI Daily Pulse"),
            "size": "Large",
            "weight": "Bolder"
        },
        {
            "type": "TextBlock",
            "text": f"{day_name}, {date_str} • Curated by Gemini for our Salesforce Team",
            "isSubtle": True,
            "spacing": "None"
        }
    ]

    newly_posted = []
    for s in curated.get("stories", []):
        idx = s["id"]
        if 0 <= idx < len(candidates):
            orig = candidates[idx]
            body.append(build_story_container(s, orig))
            newly_posted.append({
                "url": orig["link"],
                "title": s["headline"],
                "date": date_str
            })

    if not newly_posted:
        print("Gemini selected 0 valid stories; skipping post.")
        return

    quiz_items = curated.get("friday_quiz", [])
    if is_friday and quiz_items:
        quiz_blocks = [
            {
                "type": "TextBlock",
                "text": "🎯 Friday 60-Second Knowledge Check",
                "weight": "Bolder",
                "color": "Attention"
            }
        ]
        for q_idx, q in enumerate(quiz_items, start=1):
            quiz_blocks.append({
                "type": "TextBlock",
                "text": f"**Q{q_idx}. {q['question']}**\n{q['options']}",
                "wrap": True,
                "spacing": "Small"
            })
        quiz_blocks.append({
            "type": "ActionSet",
            "actions": [
                {
                    "type": "Action.ShowCard",
                    "title": "Reveal Answers",
                    "card": {
                        "type": "AdaptiveCard",
                        "body": [
                            {
                                "type": "TextBlock",
                                "text": "\n\n".join(
                                    f"**Q{i}:** {q['answer_explanation']}"
                                    for i, q in enumerate(quiz_items, start=1)
                                ),
                                "wrap": True
                            }
                        ]
                    }
                }
            ]
        })
        body.append({
            "type": "Container",
            "separator": True,
            "spacing": "Medium",
            "items": quiz_blocks
        })

    body.append({
        "type": "Container",
        "separator": True,
        "spacing": "Medium",
        "style": "emphasis",
        "items": [
            {
                "type": "TextBlock",
                "text": f"💬 {curated.get('engagement_hook', 'Which update matters most for our client orgs?')}",
                "wrap": True,
                "weight": "Bolder"
            }
        ]
    })

    if config.get("feedback_link"):
        body.append({
            "type": "ActionSet",
            "actions": [
                {
                    "type": "Action.OpenUrl",
                    "title": "Submit Team Tip / POC Feedback",
                    "url": config["feedback_link"]
                }
            ]
        })

    card_payload = {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": {
                    "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                    "type": "AdaptiveCard",
                    "version": "1.4",
                    "body": body
                }
            }
        ]
    }

    req = urllib.request.Request(
        webhook_url,
        data=json.dumps(card_payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST"
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        print(f"Successfully posted to Teams! HTTP {resp.status}")

    updated_items = history.get("posted_items", []) + newly_posted
    history["posted_items"] = updated_items[-200:]
    save_json("history.json", history)


if __name__ == "__main__":
    main()
