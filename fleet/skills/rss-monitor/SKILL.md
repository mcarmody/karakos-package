---
name: rss-monitor
description: "Track RSS feeds and surface new posts in the morning briefing. Use to add, remove, list or check a feed or Substack."
metadata:
  emoji: "📰"
  requires:
    - bins: ["curl", "grep", "sed"]
---

# RSS Monitor

Monitor RSS feeds and surface new content. Integrated with the daily morning briefing.

## Tools

- `check_rss_feeds` — Poll configured feeds for new posts
- `add_feed` — Add a new RSS feed to monitor
- `remove_feed` — Stop monitoring a feed
- `list_feeds` — Show all monitored feeds

## Feed Format

Feeds are stored in `feeds.json`:

```json
{
  "feeds": [
    {
      "label": "Example Blog",
      "url": "https://blog.example.com/feed/",
      "active": true
    },
    {
      "label": "Another Blog",
      "url": "https://another.example.com/feed",
      "active": true
    }
  ]
}
```

## State Tracking

Latest posts per feed are tracked in `state.json`:

```json
{
  "https://blog.example.com/feed/": {
    "lastChecked": "2026-02-05T16:00:00Z",
    "lastTitle": "Article Title",
    "lastLink": "https://blog.example.com/p/article-slug",
    "lastPubDate": "2026-02-05T10:00:00Z"
  }
}
```

## Morning Briefing Integration

The reading section of the daily brief pulls the latest post from each active feed:

```
📰 Reading
Example Blog: [latest title]
Another Blog: [latest title]
```

Clicking a title links to the full post.
