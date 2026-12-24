#!/usr/bin/env python3
"""
linear.py: general Linear helper for project boards.

Reads LINEAR_API_KEY from the environment, else from the workspace .env.
One Linear team per project/game.

Usage:
  linear.py teams
  linear.py create-team KEY "Name"
  linear.py states TEAM
  linear.py projects TEAM
  linear.py create-project TEAM "Name" [--desc-file F] [--state planned|started|backlog]
  linear.py issues TEAM [--state NAME] [--project NAME] [--all] [--json]
  linear.py issue ID                       # e.g. NAUT-12
  linear.py create-issue TEAM "Title" [--desc-file F] [--priority 0-4]
            [--state NAME] [--project NAME] [--labels a,b] [--estimate N] [--parent ID]
  linear.py update ID [--state NAME] [--title T] [--desc-file F] [--priority N]
            [--project NAME] [--parent ID]
  linear.py comment ID --file F
  linear.py search TEAM "text"
  linear.py archive ID [ID ...]           # archive specific issues
  linear.py archive-closed TEAM [--older-than DAYS] [--dry-run]
                                           # archive every Done/Canceled issue
  linear.py count                          # non-archived issues per team (a plan may cap this)

Prose never goes in argv: use --desc-file / --file for anything longer than
a title. Exit 1 on any GraphQL error, with the message on stderr.
"""

import argparse
import json
import os
import pathlib
import sys
import urllib.request

from pathlib import Path
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = pathlib.Path(os.environ.get("KARAKOS_WORKSPACE") or _paths.home())
API = "https://api.linear.app/graphql"


def api_key() -> str:
    key = os.environ.get("LINEAR_API_KEY")
    if key:
        return key
    env = _paths.home() / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("LINEAR_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    sys.exit("linear.py: LINEAR_API_KEY not set and not in .env")


def gql(query: str, variables: dict | None = None) -> dict:
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(API, data=body, headers={
        "Content-Type": "application/json",
        "Authorization": api_key(),
    })
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.load(r)
    if out.get("errors"):
        sys.exit("linear.py: " + "; ".join(e.get("message", "?") for e in out["errors"]))
    return out["data"]


def team_by_key(key: str) -> dict:
    d = gql('query($k:String!){ teams(filter:{key:{eq:$k}}) { nodes { id key name } } }', {"k": key})
    nodes = d["teams"]["nodes"]
    if not nodes:
        sys.exit(f"linear.py: no team with key {key}")
    return nodes[0]


def state_id(team_id: str, name: str) -> str:
    d = gql('query($t:String!){ team(id:$t){ states { nodes { id name type } } } }', {"t": team_id})
    for s in d["team"]["states"]["nodes"]:
        if s["name"].lower() == name.lower():
            return s["id"]
    names = [s["name"] for s in d["team"]["states"]["nodes"]]
    sys.exit(f"linear.py: no state '{name}' on team; have {names}")


def project_id(team_id: str, name: str) -> str:
    d = gql('query($t:String!){ team(id:$t){ projects { nodes { id name } } } }', {"t": team_id})
    for p in d["team"]["projects"]["nodes"]:
        if p["name"].lower() == name.lower():
            return p["id"]
    sys.exit(f"linear.py: no project '{name}' on team")


def issue_by_identifier(ident: str) -> dict:
    d = gql('query($i:String!){ issue(id:$i){ id identifier title description priority url '
            'state { name } project { name } team { id key } parent { identifier } '
            'labels { nodes { name } } createdAt updatedAt } }', {"i": ident})
    return d["issue"]


def read_file(path: str | None) -> str | None:
    if not path:
        return None
    return pathlib.Path(path).read_text()


def cmd_teams(_a):
    d = gql('{ teams { nodes { id key name issueCount } } }')
    for t in d["teams"]["nodes"]:
        print(f"{t['key']:6} {t['name']}  issues={t['issueCount']}  id={t['id']}")


def cmd_create_team(a):
    d = gql('mutation($k:String!,$n:String!){ teamCreate(input:{key:$k,name:$n}) { success team { id key name } } }',
            {"k": a.key, "n": a.name})
    t = d["teamCreate"]["team"]
    print(f"created {t['key']} {t['name']} id={t['id']}")


def cmd_states(a):
    t = team_by_key(a.team)
    d = gql('query($t:String!){ team(id:$t){ states { nodes { id name type position } } } }', {"t": t["id"]})
    for s in sorted(d["team"]["states"]["nodes"], key=lambda s: s["position"]):
        print(f"{s['name']:12} {s['type']:10} {s['id']}")


def cmd_projects(a):
    t = team_by_key(a.team)
    d = gql('query($t:String!){ team(id:$t){ projects { nodes { id name state progress url '
            'targetDate projectMilestones { nodes { name targetDate } } } } } }', {"t": t["id"]})
    for p in d["team"]["projects"]["nodes"]:
        ms = ", ".join(m["name"] for m in p["projectMilestones"]["nodes"])
        print(f"{p['name']} | {p['state']} | {int((p['progress'] or 0)*100)}% | target={p['targetDate']} | {p['url']}")
        if ms:
            print(f"    milestones: {ms}")


def cmd_create_project(a):
    t = team_by_key(a.team)
    inp = {"name": a.name, "teamIds": [t["id"]]}
    desc = read_file(a.desc_file)
    if desc:
        inp["description"] = desc
    if a.state:
        inp["state"] = a.state
    d = gql('mutation($i:ProjectCreateInput!){ projectCreate(input:$i) { success project { id name url } } }', {"i": inp})
    p = d["projectCreate"]["project"]
    print(f"created project {p['name']} id={p['id']} {p['url']}")


def cmd_issues(a):
    t = team_by_key(a.team)
    flt = {"team": {"key": {"eq": a.team}}}
    if a.state:
        flt["state"] = {"name": {"eqIgnoreCase": a.state}}
    elif not a.all:
        flt["state"] = {"type": {"nin": ["completed", "canceled", "duplicate"]}}
    if a.project:
        flt["project"] = {"name": {"eqIgnoreCase": a.project}}
    d = gql('query($f:IssueFilter!){ issues(first:200, filter:$f, orderBy:updatedAt) { nodes { identifier title '
            'priority url state { name } project { name } parent { identifier } updatedAt } } }', {"f": flt})
    nodes = d["issues"]["nodes"]
    if a.json:
        print(json.dumps(nodes, indent=2))
        return
    for i in nodes:
        proj = (i["project"] or {}).get("name") or "-"
        par = f" (child of {i['parent']['identifier']})" if i.get("parent") else ""
        print(f"{i['identifier']:10} P{i['priority']} {i['state']['name']:12} {i['title'][:80]} | {proj}{par}")
    if not nodes:
        print(f"(no matching issues on {a.team})")


def cmd_issue(a):
    i = issue_by_identifier(a.id)
    print(f"{i['identifier']}  {i['title']}")
    print(f"state={i['state']['name']} priority={i['priority']} project={(i['project'] or {}).get('name')} "
          f"parent={(i['parent'] or {}).get('identifier')} labels={[l['name'] for l in i['labels']['nodes']]}")
    print(i["url"])
    if i.get("description"):
        print("---")
        print(i["description"])


def cmd_create_issue(a):
    t = team_by_key(a.team)
    inp = {"teamId": t["id"], "title": a.title}
    desc = read_file(a.desc_file)
    if desc:
        inp["description"] = desc
    if a.priority is not None:
        inp["priority"] = a.priority
    if a.state:
        inp["stateId"] = state_id(t["id"], a.state)
    if a.project:
        inp["projectId"] = project_id(t["id"], a.project)
    if a.estimate is not None:
        inp["estimate"] = a.estimate
    if a.parent:
        inp["parentId"] = issue_by_identifier(a.parent)["id"]
    if a.labels:
        d = gql('query($t:String!){ team(id:$t){ labels { nodes { id name } } } }', {"t": t["id"]})
        have = {l["name"].lower(): l["id"] for l in d["team"]["labels"]["nodes"]}
        ids = []
        for name in a.labels.split(","):
            name = name.strip()
            if name.lower() not in have:
                r = gql('mutation($i:IssueLabelCreateInput!){ issueLabelCreate(input:$i){ issueLabel { id } } }',
                        {"i": {"name": name, "teamId": t["id"]}})
                have[name.lower()] = r["issueLabelCreate"]["issueLabel"]["id"]
            ids.append(have[name.lower()])
        inp["labelIds"] = ids
    d = gql('mutation($i:IssueCreateInput!){ issueCreate(input:$i) { success issue { identifier url } } }', {"i": inp})
    i = d["issueCreate"]["issue"]
    print(f"{i['identifier']} {i['url']}")


def cmd_update(a):
    cur = issue_by_identifier(a.id)
    inp = {}
    if a.state:
        inp["stateId"] = state_id(cur["team"]["id"], a.state)
    if a.title:
        inp["title"] = a.title
    desc = read_file(a.desc_file)
    if desc:
        inp["description"] = desc
    if a.priority is not None:
        inp["priority"] = a.priority
    if a.project:
        inp["projectId"] = project_id(cur["team"]["id"], a.project)
    if a.parent:
        inp["parentId"] = issue_by_identifier(a.parent)["id"]
    if not inp:
        sys.exit("linear.py: nothing to update")
    d = gql('mutation($id:String!,$i:IssueUpdateInput!){ issueUpdate(id:$id,input:$i) { success issue { identifier state { name } } } }',
            {"id": cur["id"], "i": inp})
    i = d["issueUpdate"]["issue"]
    print(f"{i['identifier']} -> {i['state']['name']}")


def cmd_comment(a):
    cur = issue_by_identifier(a.id)
    body = read_file(a.file)
    d = gql('mutation($i:CommentCreateInput!){ commentCreate(input:$i) { success comment { url } } }',
            {"i": {"issueId": cur["id"], "body": body}})
    print(d["commentCreate"]["comment"]["url"])


def cmd_search(a):
    d = gql('query($t:String!,$q:String!){ issues(first:50, filter:{team:{key:{eq:$t}}, title:{containsIgnoreCase:$q}}) '
            '{ nodes { identifier title state { name } } } }', {"t": a.team, "q": a.text})
    for i in d["issues"]["nodes"]:
        print(f"{i['identifier']:10} {i['state']['name']:12} {i['title']}")


def cmd_archive(a):
    for ident in a.ids:
        cur = issue_by_identifier(ident)
        gql('mutation($i:String!){ issueArchive(id:$i) { success } }', {"i": cur["id"]})
        print(f"archived {ident}")


def _all_issues(team: str | None = None) -> list[dict]:
    out, after = [], None
    flt = {"team": {"key": {"eq": team}}} if team else {}
    while True:
        d = gql('query($a:String,$f:IssueFilter){ issues(first:250, after:$a, filter:$f) { nodes { id identifier title '
                'team { key } state { type } completedAt canceledAt } pageInfo { hasNextPage endCursor } } }',
                {"a": after, "f": flt})
        out += d["issues"]["nodes"]
        if not d["issues"]["pageInfo"]["hasNextPage"]:
            return out
        after = d["issues"]["pageInfo"]["endCursor"]


def cmd_archive_closed(a):
    import datetime as dt
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=a.older_than or 0)
    n = 0
    for i in _all_issues(a.team):
        if i["state"]["type"] not in ("completed", "canceled"):
            continue
        when = i["completedAt"] or i["canceledAt"]
        if a.older_than and when and dt.datetime.fromisoformat(when.replace("Z", "+00:00")) > cutoff:
            continue
        if not a.dry_run:
            gql('mutation($i:String!){ issueArchive(id:$i) { success } }', {"i": i["id"]})
        print(f"{'would archive' if a.dry_run else 'archived'} {i['identifier']:10} {i['title']}")
        n += 1
    print(f"{n} issue(s) {'eligible' if a.dry_run else 'archived'}")


def cmd_count(_a):
    from collections import Counter
    c = Counter(i["team"]["key"] for i in _all_issues())
    for k, v in sorted(c.items()):
        print(f"{k:8} {v}")
    print(f"{'total':8} {sum(c.values())}  (free plan limit 250)")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("teams").set_defaults(fn=cmd_teams)
    s = sub.add_parser("create-team"); s.add_argument("key"); s.add_argument("name"); s.set_defaults(fn=cmd_create_team)
    s = sub.add_parser("states"); s.add_argument("team"); s.set_defaults(fn=cmd_states)
    s = sub.add_parser("projects"); s.add_argument("team"); s.set_defaults(fn=cmd_projects)
    s = sub.add_parser("create-project"); s.add_argument("team"); s.add_argument("name")
    s.add_argument("--desc-file"); s.add_argument("--state"); s.set_defaults(fn=cmd_create_project)
    s = sub.add_parser("issues"); s.add_argument("team"); s.add_argument("--state"); s.add_argument("--project")
    s.add_argument("--all", action="store_true"); s.add_argument("--json", action="store_true"); s.set_defaults(fn=cmd_issues)
    s = sub.add_parser("issue"); s.add_argument("id"); s.set_defaults(fn=cmd_issue)
    s = sub.add_parser("create-issue"); s.add_argument("team"); s.add_argument("title")
    s.add_argument("--desc-file"); s.add_argument("--priority", type=int); s.add_argument("--state")
    s.add_argument("--project"); s.add_argument("--labels"); s.add_argument("--estimate", type=int)
    s.add_argument("--parent"); s.set_defaults(fn=cmd_create_issue)
    s = sub.add_parser("update"); s.add_argument("id"); s.add_argument("--state"); s.add_argument("--title")
    s.add_argument("--desc-file"); s.add_argument("--priority", type=int); s.add_argument("--project")
    s.add_argument("--parent"); s.set_defaults(fn=cmd_update)
    s = sub.add_parser("comment"); s.add_argument("id"); s.add_argument("--file", required=True); s.set_defaults(fn=cmd_comment)
    s = sub.add_parser("search"); s.add_argument("team"); s.add_argument("text"); s.set_defaults(fn=cmd_search)
    s = sub.add_parser("archive"); s.add_argument("ids", nargs="+"); s.set_defaults(fn=cmd_archive)
    s = sub.add_parser("archive-closed"); s.add_argument("team"); s.add_argument("--older-than", type=int)
    s.add_argument("--dry-run", action="store_true"); s.set_defaults(fn=cmd_archive_closed)
    sub.add_parser("count").set_defaults(fn=cmd_count)
    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
