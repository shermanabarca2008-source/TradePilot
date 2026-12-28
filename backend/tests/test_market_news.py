from datetime import datetime, timezone, timedelta
import httpx
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.news import market_news as news
from app.market_data.request_guard import RequestGuard

@pytest.fixture(autouse=True)
def isolate_news(monkeypatch, tmp_path):
    monkeypatch.setenv('MARKETNEWSAPI_KEY', 'test-news-key')
    monkeypatch.setattr(news, 'guard', RequestGuard(tmp_path / 'news.sqlite3', minute_limit=4, daily_limit=40))
    def blocked(*args, **kwargs):
        pytest.fail('No se permiten peticiones externas en pruebas de noticias')
    monkeypatch.setattr(httpx, 'get', blocked)

def article(**overrides):
    return {'id':'test1','title':'Titular de prueba','url':'https://example.com/article',
            'published_at':(datetime.now(timezone.utc)-timedelta(hours=1)).isoformat(),
            'category':'stocks','source':{'name':'Test'},'tickers':['AAPL'],
            'summary':None, 'sentiment':{'headline':{'score':0.6,'label':'positive'}}, **overrides}

def fake(monkeypatch, rows=None, status=200, payload=None):
    calls=[]
    def get(url, **kwargs):
        calls.append((url,kwargs))
        return httpx.Response(status, request=httpx.Request('GET',url), json=payload if payload is not None else {'data': rows if rows is not None else [article()], 'meta':{'delayed_minutes':15}})
    monkeypatch.setattr(httpx,'get',get)
    return calls

def test_news_auth_and_batch(monkeypatch):
    calls=fake(monkeypatch)
    data=news.MarketNewsClient().latest(tickers='MSFT,aapl,AAPL')
    assert calls[0][1]['headers']['Authorization']=='Bearer test-news-key'
    assert calls[0][1]['params']['tickers']=='AAPL,MSFT'
    assert data['sentiment']['mean_score']==0.6
    assert data['delayed_minutes']==15

def test_news_cache(monkeypatch):
    calls=fake(monkeypatch)
    news.MarketNewsClient().latest(tickers='AAPL,MSFT')
    news.MarketNewsClient().latest(tickers='msft,aapl')
    assert len(calls)==1
    assert news.local_usage()['cache_hits']==1

def test_news_unknown_sentiment(monkeypatch):
    fake(monkeypatch,[article(sentiment=None)])
    data=news.MarketNewsClient().latest()
    assert data['sentiment']['unknown']==1 and data['sentiment']['mean_score'] is None

def test_news_dedup_and_invalid(monkeypatch):
    row=article()
    fake(monkeypatch,[row,row,article(id='bad',url='javascript:alert(1)'),article(id='future',published_at='2999-01-01T00:00:00Z')])
    assert news.MarketNewsClient().latest()['count']==1

def test_news_empty(monkeypatch):
    fake(monkeypatch,[])
    assert news.MarketNewsClient().latest()['sentiment']['mean_score'] is None

def test_news_missing_key(monkeypatch):
    monkeypatch.delenv('MARKETNEWSAPI_KEY')
    with pytest.raises(news.NewsError) as exc:
        news.MarketNewsClient()
    assert exc.value.code==503

def test_news_provider_limit(monkeypatch):
    calls=fake(monkeypatch,status=429)
    for _ in range(2):
        with pytest.raises(news.NewsError) as exc:
            news.MarketNewsClient().latest()
        assert exc.value.code==429
    assert len(calls)==2

def test_news_local_limit(monkeypatch,tmp_path):
    monkeypatch.setattr(news,'guard',RequestGuard(tmp_path/'limit.sqlite3',minute_limit=4,daily_limit=1))
    calls=fake(monkeypatch)
    news.MarketNewsClient().latest(tickers='AAPL')
    with pytest.raises(news.NewsError) as exc:
        news.MarketNewsClient().latest(tickers='MSFT')
    assert exc.value.code==429 and len(calls)==1

def test_news_invalid_response(monkeypatch):
    fake(monkeypatch,payload={'data':'wrong'})
    with pytest.raises(news.NewsError):
        news.MarketNewsClient().latest()

def test_news_api(monkeypatch):
    calls=fake(monkeypatch)
    client=TestClient(app)
    assert client.get('/news/latest?tickers=AAPL').json()['count']==1
    assert client.get('/news/local-usage').json()['daily_used']==1
    assert len(calls)==1

def test_news_api_validation():
    client=TestClient(app)
    assert client.get('/news/latest?category=invalid').status_code==422
    assert client.get('/news/latest?limit=31').status_code==422
    assert client.get('/news/latest?category=forex&tickers=AAPL').status_code==400
