"""Finding a site's recent articles: feeds, sitemaps and what to fetch. No network."""

from __future__ import annotations

import datetime as dt

from src.sources.sites import (
    Entry,
    feed_links,
    parse_date,
    parse_feed,
    parse_sitemap,
    pick_articles,
    pick_child_sitemaps,
    section_prefixes,
)

NOV_10 = dt.date(2026, 11, 10)
NOV_11 = dt.date(2026, 11, 11)


def test_dates_are_read_as_the_day_in_maine() -> None:
    # 2 a.m. UTC on the 11th is still the evening of the 10th in Maine.
    assert parse_date("Wed, 11 Nov 2026 02:00:00 +0000") == NOV_10
    assert parse_date("2026-11-11T02:00:00Z") == NOV_10
    assert parse_date("2026-11-10") == NOV_10
    assert parse_date("2026-11-10 garbage") == NOV_10
    assert parse_date("") is None and parse_date("soon") is None


def test_rss_and_atom_items_carry_link_title_and_date() -> None:
    rss = """<rss><channel><item><title>Selectboard meets</title>
      <link>https://paper.com/2026/11/10/selectboard/</link>
      <pubDate>Tue, 10 Nov 2026 14:00:00 -0500</pubDate></item>
      <item><title>Undated</title><guid>https://paper.com/undated/</guid></item>
    </channel></rss>"""
    first, second = parse_feed(rss, "https://paper.com/feed/")
    assert first == Entry(
        "https://paper.com/2026/11/10/selectboard/", "Selectboard meets", NOV_10, "feed"
    )
    assert second.url == "https://paper.com/undated/" and second.published is None

    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Budget</title>
      <link rel="alternate" href="/budget/"/><link rel="replies" href="/budget/comments/"/>
      <published>2026-11-11T09:00:00-05:00</published></entry></feed>"""
    (entry,) = parse_feed(atom, "https://blog.org/feed.atom")
    assert entry.url == "https://blog.org/budget/" and entry.published == NOV_11


def test_sitemaps_give_children_and_tell_publication_dates_from_edit_dates() -> None:
    index = """<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
      <sitemap><loc>https://s.com/post-sitemap1.xml</loc><lastmod>2025-01-01</lastmod></sitemap>
      <sitemap><loc>https://s.com/post-sitemap2.xml</loc><lastmod>2026-11-11</lastmod></sitemap>
      <sitemap><loc>https://s.com/page-sitemap.xml</loc><lastmod>2026-11-11</lastmod></sitemap>
    </sitemapindex>"""
    children, entries = parse_sitemap(index, "https://s.com/sitemap_index.xml")
    assert entries == [] and len(children) == 3
    # Only the recent post sitemap: the old one is past, pages never hold articles.
    assert pick_child_sitemaps(children, NOV_10) == ["https://s.com/post-sitemap2.xml"]

    urlset = """<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"
        xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">
      <url><loc>https://s.com/a/</loc><news:news><news:publication_date>2026-11-10T08:00:00-05:00</news:publication_date>
        <news:title>A</news:title></news:news></url>
      <url><loc>https://s.com/b/</loc><lastmod>2026-11-11</lastmod></url>
    </urlset>"""
    _, (a, b) = parse_sitemap(urlset, "https://s.com/news-sitemap.xml")
    assert (a.published, a.source, a.title) == (NOV_10, "sitemap", "A")
    assert (b.published, b.source) == (NOV_11, "lastmod")


def test_undated_child_sitemaps_are_read_newest_numbered_first() -> None:
    children = [(f"https://s.com/post-sitemap{n}.xml", None) for n in (1, 2, 3)]
    children.append(("https://s.com/category-sitemap.xml", None))
    assert pick_child_sitemaps(children, NOV_10)[0] == "https://s.com/post-sitemap3.xml"


def test_a_page_advertises_its_feeds_but_not_comment_feeds() -> None:
    html = """<head>
      <link rel="alternate" type="application/rss+xml" href="/feed/">
      <link rel="alternate" type="application/rss+xml" href="/comments/feed/">
      <link rel="stylesheet" href="/style.css"></head>"""
    assert feed_links(html, "https://paper.com/") == ["https://paper.com/feed/"]


def test_a_section_outlet_narrows_the_sitemap_but_a_category_page_does_not() -> None:
    assert section_prefixes(["https://maine.gov/ifw/"]) == ["/ifw/"]
    assert section_prefixes(["https://thecounty.me/category/star-herald/"]) == []
    assert section_prefixes(["https://paper.com/"]) == []
    assert section_prefixes(["https://paper.com/index.shtml"]) == []


def test_picking_keeps_the_period_and_drops_pages_that_are_not_articles() -> None:
    entries = [
        Entry("https://p.com/new/", "New", NOV_11, "feed"),
        Entry("https://p.com/new/#comments", "Again", NOV_11, "feed"),
        Entry("https://p.com/old/", "Old", dt.date(2026, 11, 1), "feed"),
        Entry("https://p.com/flyer.pdf", "Flyer", NOV_10, "feed"),
        Entry("https://p.com/", "Home", NOV_11, "lastmod"),
        Entry("https://p.com/undated/", None, None, "feed"),
        Entry("https://p.com/no-date-sitemap/", None, None, "lastmod"),
        Entry("https://p.com/other/x/", None, NOV_10, "sitemap"),
    ]
    picked = pick_articles(entries, NOV_10, NOV_11)
    assert [e.url for e in picked] == [
        "https://p.com/new/",
        "https://p.com/other/x/",
        "https://p.com/undated/",
    ]
    narrowed = pick_articles(entries, NOV_10, NOV_11, prefixes=["/new/"])
    # The prefix narrows what a sitemap lists; a feed is already the outlet's own.
    assert [e.url for e in narrowed] == ["https://p.com/new/", "https://p.com/undated/"]
