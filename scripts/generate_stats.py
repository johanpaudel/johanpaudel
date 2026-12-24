#!/usr/bin/env python3
"""Generate stats.svg and streak.svg for johanpaudel GitHub profile README.

Includes anonymized private contributions exposed on the profile when
'Include private contributions on my profile' is enabled.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import sys
import urllib.request

USERNAME = os.environ.get("GH_USERNAME", "johanpaudel")


def graphql_request(token: str, query: str, variables: dict) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{USERNAME}-profile-stats-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if "errors" in data:
        raise RuntimeError(f"GraphQL error: {data['errors']}")
    return data["data"]


def fetch_all_data(token: str, username: str) -> dict:
    user_q = """
    query($u: String!) {
      user(login: $u) {
        createdAt
        followers { totalCount }
        repositories(ownerAffiliations: OWNER, isFork: false, first: 100) {
          nodes { stargazerCount }
        }
        lastYear: contributionsCollection {
          totalCommitContributions
          restrictedContributionsCount
          totalPullRequestContributions
          totalPullRequestReviewContributions
          totalIssueContributions
          totalRepositoriesWithContributedCommits
          contributionCalendar {
            totalContributions
          }
        }
      }
    }
    """
    base = graphql_request(token, user_q, {"u": username})["user"]
    created_dt = dt.datetime.fromisoformat(base["createdAt"].replace("Z", "+00:00"))
    now_utc = dt.datetime.now(dt.timezone.utc)

    year_q = """
    query($u: String!, $from: DateTime!, $to: DateTime!) {
      user(login: $u) {
        contributionsCollection(from: $from, to: $to) {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                date
                contributionCount
              }
            }
          }
        }
      }
    }
    """
    total_all_time = 0
    days_map: dict[str, int] = {}
    for year in range(created_dt.year, now_utc.year + 1):
        f_str = f"{year}-01-01T00:00:00Z"
        t_str = f"{year}-12-31T23:59:59Z"
        y_data = graphql_request(token, year_q, {"u": username, "from": f_str, "to": t_str})
        cal = y_data["user"]["contributionsCollection"]["contributionCalendar"]
        total_all_time += cal["totalContributions"]
        for wk in cal["weeks"]:
            for day in wk["contributionDays"]:
                days_map[day["date"]] = day["contributionCount"]

    return {
        "created_at": created_dt,
        "followers": base["followers"]["totalCount"],
        "stars": sum(r["stargazerCount"] for r in base["repositories"]["nodes"]),
        "last_year": base["lastYear"],
        "total_all_time": total_all_time,
        "days_map": days_map,
    }


def exp_cdf(x: float) -> float:
    return 1.0 - (2.0 ** (-x))


def log_normal_cdf(x: float) -> float:
    return x / (1.0 + x)


def calculate_rank(commits: int, prs: int, issues: int, reviews: int, stars: int, followers: int) -> tuple[str, float]:
    # Matches github-readme-stats calculateRank algorithm
    commits_median, commits_weight = 250.0, 2.0
    prs_median, prs_weight = 50.0, 3.0
    issues_median, issues_weight = 25.0, 1.0
    reviews_median, reviews_weight = 2.0, 1.0
    stars_median, stars_weight = 50.0, 4.0
    followers_median, followers_weight = 10.0, 1.0

    total_weight = commits_weight + prs_weight + issues_weight + reviews_weight + stars_weight + followers_weight
    rank = 1.0 - (
        commits_weight * exp_cdf(commits / commits_median)
        + prs_weight * exp_cdf(prs / prs_median)
        + issues_weight * exp_cdf(issues / issues_median)
        + reviews_weight * exp_cdf(reviews / reviews_median)
        + stars_weight * log_normal_cdf(stars / stars_median)
        + followers_weight * log_normal_cdf(followers / followers_median)
    ) / total_weight

    percentile = rank * 100.0
    thresholds = [
        (1.0, "S"),
        (12.5, "A+"),
        (25.0, "A"),
        (37.5, "A-"),
        (50.0, "B+"),
        (62.5, "B"),
        (75.0, "B-"),
        (87.5, "C+"),
        (100.0, "C"),
    ]
    level = "C"
    for t, label in thresholds:
        if percentile <= t:
            level = label
            break
    return level, percentile


def fmt_short_date(d_str: str, include_year: bool = False) -> str:
    d = dt.date.fromisoformat(d_str)
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    if include_year:
        return f"{months[d.month - 1]} {d.day}, {d.year}"
    return f"{months[d.month - 1]} {d.day}"


def fmt_range(start: str | None, end: str | None, today_year: int) -> str:
    if not start or not end:
        return "No Streak"
    if start == end:
        y = int(start[:4])
        return fmt_short_date(start, include_year=(y != today_year))
    y1, y2 = int(start[:4]), int(end[:4])
    inc = (y1 != y2) or (y2 != today_year)
    return f"{fmt_short_date(start, inc)} - {fmt_short_date(end, inc)}"


def compute_streaks(days_map: dict[str, int], created_date: dt.date) -> dict:
    # Check up through today in Nepal time (+05:45) / UTC max date present with data or today UTC
    nepal_today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=45)).date()
    sorted_dates = sorted(
        d for d in days_map.keys()
        if created_date <= dt.date.fromisoformat(d) <= nepal_today
    )

    longest_len = 0
    longest_start = None
    longest_end = None

    cur_len = 0
    cur_start = None
    cur_end = None

    for d_str in sorted_dates:
        c = days_map[d_str]
        if c > 0:
            if cur_len == 0:
                cur_start = d_str
            cur_len += 1
            cur_end = d_str
            if cur_len > longest_len:
                longest_len = cur_len
                longest_start = cur_start
                longest_end = cur_end
        else:
            # If today has 0 contributions so far, don't reset yesterday's active streak yet
            if dt.date.fromisoformat(d_str) == nepal_today:
                continue
            cur_len = 0
            cur_start = None
            cur_end = None

    return {
        "current_len": cur_len,
        "current_range": fmt_range(cur_start, cur_end, nepal_today.year) if cur_len > 0 else fmt_short_date(nepal_today.isoformat()),
        "longest_len": longest_len,
        "longest_range": fmt_range(longest_start, longest_end, nepal_today.year),
        "today_year": nepal_today.year,
    }


def render_stats_svg(username: str, stars: int, commits: int, prs: int, issues: int, repos: int, grade: str, percentile: float) -> str:
    r = 40.0
    circumference = 2.0 * math.pi * r
    progress = max(0.05, min(1.0, (100.0 - percentile) / 100.0))
    dashoffset = circumference * (1.0 - progress)

    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="467" height="195" viewBox="0 0 467 195" fill="none" role="img" aria-label="{username}'s GitHub Stats">
  <style>
    .header {{ font: 600 18px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #14b8a6; }}
    .stat {{ font: 600 14px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #94a3b8; }}
    .bold {{ font-weight: 700; }}
    .rank-text {{ font: 800 24px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #94a3b8; }}
  </style>

  <text x="25" y="35" class="header">{username}'s GitHub Stats</text>

  <!-- Rank Ring -->
  <g transform="translate(375, 112)">
    <circle cx="0" cy="0" r="{r:.0f}" stroke="#14b8a6" stroke-opacity="0.2" stroke-width="6" fill="none"/>
    <circle cx="0" cy="0" r="{r:.0f}" stroke="#14b8a6" stroke-width="6" fill="none"
      stroke-linecap="round" transform="rotate(-90)"
      stroke-dasharray="{circumference:.2f}" stroke-dashoffset="{dashoffset:.2f}"/>
    <text x="0" y="1" text-anchor="middle" dominant-baseline="central" class="rank-text">{grade}</text>
  </g>

  <!-- Row 1: Total Stars Earned -->
  <g transform="translate(25, 54)">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="#38bdf8">
      <path fill-rule="evenodd" d="M8 .25a.75.75 0 01.673.418l1.882 3.815 4.21.612a.75.75 0 01.416 1.279l-3.046 2.97.719 4.192a.75.75 0 01-1.088.791L8 12.347l-3.766 1.98a.75.75 0 01-1.088-.79l.72-4.194L.818 6.374a.75.75 0 01.416-1.28l4.21-.611L7.327.668A.75.75 0 018 .25zm0 2.445L6.615 5.5a.75.75 0 01-.564.41l-3.097.45 2.24 2.184a.75.75 0 01.216.664l-.528 3.084 2.769-1.456a.75.75 0 01.698 0l2.77 1.456-.53-3.084a.75.75 0 01.216-.664l2.24-2.183-3.096-.45a.75.75 0 01-.564-.41L8 2.694v.001z"/>
    </svg>
    <text x="25" y="12.5" class="stat">Total Stars Earned:</text>
    <text x="200" y="12.5" class="stat bold">{stars}</text>
  </g>

  <!-- Row 2: Total Commits -->
  <g transform="translate(25, 79)">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="#38bdf8">
      <path fill-rule="evenodd" d="M1.643 3.143L.427 1.927A.25.25 0 000 2.104V5.75c0 .138.112.25.25.25h3.646a.25.25 0 00.177-.427L2.715 4.215a6.5 6.5 0 11-1.18 4.458.75.75 0 10-1.493.154 8.001 8.001 0 101.6-5.684zM7.75 4a.75.75 0 01.75.75v2.992l2.028.812a.75.75 0 01-.557 1.392l-2.5-1A.75.75 0 017 8.25v-3.5A.75.75 0 017.75 4z"/>
    </svg>
    <text x="25" y="12.5" class="stat">Total Commits (last year):</text>
    <text x="200" y="12.5" class="stat bold">{commits}</text>
  </g>

  <!-- Row 3: Total PRs -->
  <g transform="translate(25, 104)">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="#38bdf8">
      <path fill-rule="evenodd" d="M7.177 3.073L9.573.677A.25.25 0 0110 .854v4.792a.25.25 0 01-.427.177L7.177 3.427a.25.25 0 010-.354zM3.75 2.5a.75.75 0 100 1.5.75.75 0 000-1.5zm-2.25.75a2.25 2.25 0 113 2.122v5.256a2.251 2.251 0 11-1.5 0V5.372A2.25 2.25 0 011.5 3.25zM11 2.5h-1V4h1a1 1 0 011 1v5.628a2.251 2.251 0 101.5 0V5A2.5 2.5 0 0011 2.5zm1 10.25a.75.75 0 111.5 0 .75.75 0 01-1.5 0zM3.75 12a.75.75 0 100 1.5.75.75 0 000-1.5z"/>
    </svg>
    <text x="25" y="12.5" class="stat">Total PRs:</text>
    <text x="200" y="12.5" class="stat bold">{prs}</text>
  </g>

  <!-- Row 4: Total Issues -->
  <g transform="translate(25, 129)">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="#38bdf8">
      <path d="M8 9.5a1.5 1.5 0 100-3 1.5 1.5 0 000 3z"/>
      <path fill-rule="evenodd" d="M8 0a8 8 0 100 16A8 8 0 008 0zM1.5 8a6.5 6.5 0 1113 0 6.5 6.5 0 01-13 0z"/>
    </svg>
    <text x="25" y="12.5" class="stat">Total Issues:</text>
    <text x="200" y="12.5" class="stat bold">{issues}</text>
  </g>

  <!-- Row 5: Contributed to -->
  <g transform="translate(25, 154)">
    <svg width="16" height="16" viewBox="0 0 16 16" fill="#38bdf8">
      <path fill-rule="evenodd" d="M2 2.5A2.5 2.5 0 014.5 0h8.75a.75.75 0 01.75.75v12.5a.75.75 0 01-.75.75h-2.5a.75.75 0 110-1.5h1.75v-2h-8a1 1 0 00-.714 1.7.75.75 0 01-1.072 1.05A2.495 2.495 0 012 11.5v-9zm10.5-1V9h-8c-.356 0-.694.074-1 .208V2.5a1 1 0 011-1h8zM5 12.25v3.25a.25.25 0 00.4.2l1.45-1.087a.25.25 0 01.3 0L8.6 15.7a.25.25 0 00.4-.2v-3.25a.25.25 0 00-.25-.25h-3.5a.25.25 0 00-.25.25z"/>
    </svg>
    <text x="25" y="12.5" class="stat">Contributed to (last year):</text>
    <text x="200" y="12.5" class="stat bold">{repos}</text>
  </g>
</svg>
'''


def render_streak_svg(total_contribs: int, created_str: str, streaks: dict) -> str:
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="495" height="195" viewBox="0 0 495 195" fill="none" role="img" aria-label="GitHub Streak">
  <style>
    .num {{ font: 700 28px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #f8fafc; }}
    .label {{ font: 400 14px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #cbd5e1; }}
    .curr-label {{ font: 700 14px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #14b8a6; }}
    .date {{ font: 400 12px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, sans-serif; fill: #94a3b8; }}
  </style>

  <rect width="495" height="195" rx="4.5" fill="#0d1117"/>

  <!-- Dividers -->
  <line x1="165" y1="28" x2="165" y2="170" stroke="#e4e2e2" stroke-opacity="0.2" stroke-width="1"/>
  <line x1="330" y1="28" x2="330" y2="170" stroke="#e4e2e2" stroke-opacity="0.2" stroke-width="1"/>

  <!-- Left: Total Contributions -->
  <g transform="translate(82.5, 0)">
    <text x="0" y="79" text-anchor="middle" class="num">{total_contribs:,}</text>
    <text x="0" y="121" text-anchor="middle" class="label">Total Contributions</text>
    <text x="0" y="153" text-anchor="middle" class="date">{created_str} - Present</text>
  </g>

  <!-- Center: Current Streak -->
  <g transform="translate(247.5, 0)">
    <circle cx="0" cy="71" r="40" stroke="#14b8a6" stroke-width="5" fill="none"/>
    <circle cx="0" cy="31" r="12" fill="#0d1117"/>
    <!-- Flame Icon -->
    <g transform="translate(-9.5, 19.5) scale(0.95)">
      <path fill="#38bdf8" d="M10 0C10 0 13.5 3.6 13.5 7.2C13.5 8.6 12.8 9.8 11.7 10.5C12.4 9.5 12.3 8.1 11.5 7.1C11.5 7.1 11.1 9.6 9.3 10.6C7.7 11.5 6.8 13 6.8 14.7C6.8 16.9 8.2 18.7 10.1 19.4C6.4 18.9 3.5 15.7 3.5 11.8C3.5 6.6 8.8 3.6 10 0ZM12.8 19.4C14.3 18.6 15.3 17 15.3 15.2C15.3 12.7 13.5 10.9 13.5 10.9C13.5 10.9 16.5 12.1 16.5 15.5C16.5 17.4 15 19 12.8 19.4Z"/>
    </g>
    <text x="0" y="72" text-anchor="middle" dominant-baseline="central" class="num">{streaks['current_len']}</text>
    <text x="0" y="136" text-anchor="middle" class="curr-label">Current Streak</text>
    <text x="0" y="158" text-anchor="middle" class="date">{streaks['current_range']}</text>
  </g>

  <!-- Right: Longest Streak -->
  <g transform="translate(412.5, 0)">
    <text x="0" y="79" text-anchor="middle" class="num">{streaks['longest_len']}</text>
    <text x="0" y="121" text-anchor="middle" class="label">Longest Streak</text>
    <text x="0" y="153" text-anchor="middle" class="date">{streaks['longest_range']}</text>
  </g>
</svg>
'''


def load_from_gql_dump(path: str) -> dict:
    raw_bytes = open(path, "rb").read()
    for enc in ("utf-8-sig", "utf-16", "utf-8"):
        try:
            raw = json.loads(raw_bytes.decode(enc))
            break
        except Exception:
            continue
    u = raw["data"]["user"]
    days_map: dict[str, int] = {}
    total_all_time = 0
    for key in sorted(k for k in u.keys() if k.startswith("y20")):
        cal = u[key]["contributionCalendar"]
        total_all_time += cal["totalContributions"]
        for wk in cal["weeks"]:
            for day in wk["contributionDays"]:
                days_map[day["date"]] = day["contributionCount"]
    return {
        "created_at": u["createdAt"],
        "followers": u["followers"]["totalCount"],
        "stars": sum(r["stargazerCount"] for r in u["repositories"]["nodes"]),
        "last_year": u["lastYear"],
        "total_all_time": total_all_time,
        "days_map": days_map,
    }


def main() -> int:
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        data = load_from_gql_dump(sys.argv[1])
    else:
        token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not token:
            raise RuntimeError("GH_TOKEN or GITHUB_TOKEN environment variable is required.")
        data = fetch_all_data(token, USERNAME)

    ly = data["last_year"]
    commits = ly["totalCommitContributions"] + ly["restrictedContributionsCount"]
    prs = ly["totalPullRequestContributions"]
    reviews = ly["totalPullRequestReviewContributions"]
    issues = ly["totalIssueContributions"]
    repos = ly["totalRepositoriesWithContributedCommits"] + (1 if ly["restrictedContributionsCount"] > 0 else 0)
    stars = data["stars"]
    followers = data["followers"]

    grade, percentile = calculate_rank(commits, prs, issues, reviews, stars, followers)
    stats_svg = render_stats_svg(USERNAME, stars, commits, prs, issues, repos, grade, percentile)

    created_dt = data["created_at"]
    if isinstance(created_dt, str):
        created_dt = dt.datetime.fromisoformat(created_dt.replace("Z", "+00:00"))
    created_str = fmt_short_date(created_dt.date().isoformat(), include_year=True)
    streaks = compute_streaks(data["days_map"], created_dt.date())
    streak_svg = render_streak_svg(data["total_all_time"], created_str, streaks)

    out_dir = os.environ.get("OUT_DIR", ".")
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "stats.svg"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(stats_svg)
    with open(os.path.join(out_dir, "streak.svg"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(streak_svg)

    print(
        f"Generated stats.svg (commits={commits}, stars={stars}, grade={grade}) "
        f"and streak.svg (total={data['total_all_time']}, current={streaks['current_len']}, "
        f"longest={streaks['longest_len']} [{streaks['longest_range']}])"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
