"""Cliente de noticias de solo lectura con cuota propia y caché temporal."""
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv
from app.market_data.request_guard import RequestGuard, QuotaExceeded

BACKEND_DIR = Path(__file__).resolve().parents[2]
load_dotenv(BACKEND_DIR / '.env')
guard = RequestGuard(BACKEND_DIR / 'data' / 'market_news_credits.sqlite3',
                     minute_limit=4, daily_limit=40, max_entries=64)
BASE_URL = 'https://api.marketnewsapi.com/v1'
CATEGORIES = ('stocks', 'crypto', 'forex', 'macro')


class NewsError(Exception):
    def __init__(self, message, code=502):
        super().__init__(message)
        self.code = code


def normalize_tickers(tickers):
    if not tickers:
        return ''
    parts = tickers.upper().split(',')
    if len(parts) > 15 or any(not re.fullmatch(r'[A-Z0-9][A-Z0-9.\-]{0,19}', s.strip()) for s in parts):
        raise NewsError('Se admiten hasta 15 símbolos bursátiles separados por comas.', 400)
    return ','.join(sorted(set(s.strip() for s in parts)))


def normalize_article(row, now):
    if not isinstance(row, dict):
        return None
    ident, title, url = (row.get(k) for k in ('id', 'title', 'url'))
    if not all(isinstance(x, str) and x.strip() for x in (ident, title, url)):
        return None
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
            return None
        published = datetime.fromisoformat(row['published_at'].replace('Z', '+00:00'))
        if published.tzinfo is None or published > now:
            return None
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    source = row.get('source')
    sentiment = row.get('sentiment')
    headline = sentiment.get('headline') if isinstance(sentiment, dict) else None
    score, label = None, None
    if isinstance(headline, dict):
        raw, tone = headline.get('score'), headline.get('label')
        if (isinstance(raw, (int, float)) and not isinstance(raw, bool)
                and -1 <= raw <= 1 and isfinite(raw) and tone in ('positive', 'neutral', 'negative')):
            score, label = float(raw), tone
    return {'id': ident, 'title': title, 'url': url,
            'published_at': published.astimezone(timezone.utc).isoformat(),
            'source': source.get('name') if isinstance(source, dict) and isinstance(source.get('name'), str) else None,
            'category': row.get('category') if row.get('category') in CATEGORIES else None,
            'tickers': [s for s in row.get('tickers', []) if isinstance(s, str)] if isinstance(row.get('tickers'), list) else [],
            'summary': row.get('summary') if isinstance(row.get('summary'), str) else None,
            'sentiment_score': score, 'sentiment_label': label}


def local_usage():
    try:
        return guard.stats()
    except (sqlite3.Error, OSError):
        raise NewsError('Registro local de noticias no disponible.', 503) from None


class MarketNewsClient:
    def __init__(self):
        self.api_key = os.getenv('MARKETNEWSAPI_KEY', '').strip()
        if not self.api_key:
            raise NewsError('MARKETNEWSAPI_KEY no configurada.', 503)
        self.namespace = sha256(self.api_key.encode()).hexdigest()

    def _request(self, endpoint, params):
        try:
            response = httpx.get(f'{BASE_URL}/{endpoint}', params=params,
                                 headers={'Authorization': f'Bearer {self.api_key}'}, timeout=15)
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise NewsError(f'MarketNewsAPI rechazó la consulta ({status}).', 429 if status == 429 else 502) from None
        except httpx.TimeoutException:
            raise NewsError('Tiempo de espera agotado.', 504) from None
        except httpx.RequestError:
            raise NewsError('No se pudo conectar con MarketNewsAPI.', 503) from None
        except ValueError:
            raise NewsError('Respuesta no válida del proveedor.') from None
        if not isinstance(data, dict) or 'error' in data:
            raise NewsError('Respuesta inesperada del proveedor.')
        return data

    def _cached(self, key, ttl, fetch):
        try:
            return guard.run((self.namespace, *key), ttl, fetch)
        except QuotaExceeded as exc:
            raise NewsError(str(exc), 429) from None
        except (sqlite3.Error, OSError):
            raise NewsError('Registro local de noticias no disponible.', 503) from None

    def latest(self, category='stocks', tickers='', limit=10):
        if category not in CATEGORIES or not isinstance(limit, int) or not 1 <= limit <= 30:
            raise NewsError('Categoría o límite inválido.', 400)
        tickers = normalize_tickers(tickers)
        if tickers and category != 'stocks':
            raise NewsError('El filtro de símbolos se admite únicamente para acciones y ETF.', 400)
        params = {'category': category, 'limit': limit}
        if tickers:
            params['tickers'] = tickers
        def fetch():
            data = self._request('news', params)
            if not isinstance(data.get('data'), list) or not isinstance(data.get('meta'), dict):
                raise NewsError('Formato de noticias inesperado.')
            now = datetime.now(timezone.utc)
            articles = {}
            for row in data['data']:
                article = normalize_article(row, now)
                if article is not None and article['category'] == category:
                    articles.setdefault(article['id'], article)
            items = sorted(articles.values(), key=lambda a: a['published_at'], reverse=True)[:limit]
            counts = {name: sum(a['sentiment_label'] == name for a in items) for name in ('positive','neutral','negative')}
            scores = [a['sentiment_score'] for a in items if a['sentiment_score'] is not None]
            meta = data['meta']
            delay = meta.get('delayed_minutes')
            return {'provider': 'MarketNewsAPI', 'category': category, 'tickers': tickers.split(',') if tickers else [],
                    'fetched_at': now.isoformat(), 'delayed_minutes': delay if type(delay) is int and delay >= 0 else None,
                    'count': len(items), 'articles': items,
                    'sentiment': {**counts, 'unknown': len(items)-len(scores),
                                  'mean_score': round(sum(scores)/len(scores), 4) if scores else None},
                    'has_more': bool(meta.get('next_cursor')), 'purpose': 'context_only_not_a_trading_signal'}
        return self._cached(('news', category, tickers, limit), 900, fetch)
