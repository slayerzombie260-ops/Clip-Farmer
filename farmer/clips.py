"""Fetch a Twitch channel's most-viewed clips via the public GQL API."""
import json
import urllib.request

GQL_URL = "https://gql.twitch.tv/gql"
CLIENT_ID = "kimne78kx3ncx6brgo4mv6wki5h1ko"  # public web client id

_QUERY = """
query($login:String!,$limit:Int!,$period:ClipsPeriod!){
  user(login:$login){
    clips(criteria:{period:$period, sort:VIEWS_DESC}, first:$limit){
      edges{
        node{
          slug title viewCount durationSeconds url createdAt
          game{ displayName }
        }
      }
    }
  }
}
"""


def top_clips(channel, limit=5, period="LAST_MONTH"):
    """Return top clips: [{'id','title','url','views','duration'}, ...] sorted by views."""
    body = json.dumps({
        "query": _QUERY,
        "variables": {"login": channel, "limit": limit, "period": period},
    }).encode()
    req = urllib.request.Request(GQL_URL, data=body, headers={
        "Client-ID": CLIENT_ID,
        "Content-Type": "application/json",
    })
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.load(resp)
    if data.get("errors"):
        raise RuntimeError(f"Twitch GQL error: {data['errors']}")
    user = data.get("data", {}).get("user")
    if not user:
        raise RuntimeError(f"channel not found: {channel}")
    out = []
    for edge in user["clips"]["edges"]:
        n = edge["node"]
        out.append({
            "id": n["slug"],
            "title": n["title"],
            "url": n["url"],
            "created": n.get("createdAt"),
            "views": n.get("viewCount", 0),
            "duration": n.get("durationSeconds"),
            "game": (n.get("game") or {}).get("displayName"),
        })
    return out
