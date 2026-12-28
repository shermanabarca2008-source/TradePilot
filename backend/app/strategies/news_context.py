"""Noticias asociadas exactamente al símbolo, recientes y con datos válidos."""
from datetime import datetime, timedelta, timezone
from statistics import mean
from .rules import finite

MAX_AGE_HOURS = 48
MAX_DELAY_MINUTES = 60
MIN_ARTICLES = 2


def unavailable(status, **details):
    return {'status': status, 'article_count': 0, 'mean_score': None, **details}


def utc(value):
    try:
        dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return dt.astimezone(timezone.utc) if dt.tzinfo is not None else None
    except (AttributeError, ValueError, TypeError, OverflowError):
        return None


def summarize(payload, symbol, now):
    if not isinstance(payload, dict) or payload.get('category') != 'stocks':
        return unavailable('invalid_response')
    fetched = utc(payload.get('fetched_at'))
    delay = payload.get('delayed_minutes')
    if (fetched is None or fetched > now or now - fetched > timedelta(minutes=30)
            or type(delay) is not int or not 0 <= delay <= MAX_DELAY_MINUTES):
        return unavailable('freshness_unverified')
    rows = payload.get('articles')
    if not isinstance(rows, list):
        return unavailable('invalid_response')
    scores = {}
    for item in rows:
        if not isinstance(item, dict) or item.get('category') != 'stocks':
            continue
        ident, tickers, score = (item.get(k) for k in ('id', 'tickers', 'sentiment_score'))
        published = utc(item.get('published_at'))
        if (not isinstance(ident, str) or not ident.strip()
                or not isinstance(tickers, list)
                or symbol not in {t.upper() for t in tickers if isinstance(t, str)}
                or not finite(score) or not -1 <= score <= 1
                or published is None or published > fetched
                or now - published > timedelta(hours=MAX_AGE_HOURS)):
            continue
        scores.setdefault(ident, score)
    count = len(scores)
    return {'status': 'available' if count >= MIN_ARTICLES else 'insufficient_articles',
            'article_count': count,
            'mean_score': round(mean(scores.values()), 6) if count >= MIN_ARTICLES else None,
            'fetched_at': fetched.isoformat(), 'delayed_minutes': delay,
            'window_hours': MAX_AGE_HOURS}
