"""Vérifie la continuité d'un arrêté à l'autre sur une base isolée."""
import sqlite3
from datetime import date

import pytest

from src.annual_report import build_report
from src.config import ALL_SETTING_DEFAULTS
from src.review import monthly_review
from src.schema import schema_data


@pytest.fixture
def conn():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    schema_data(db)
    try:
        yield db
    finally:
        db.close()


def test_transfer_then_close(conn):
    conn.executemany(
        "INSERT INTO accounts(owner,name,asset_class,close_date) VALUES('abc',?,'comptes',?)",
        [('A', '2026-05-10'), ('B', None)])
    for aid, old, new, kind in [(1, 1000, 0, 'withdrawal'), (2, 0, 1000, 'deposit')]:
        conn.executemany("INSERT INTO valuations(account_id,val_date,value) VALUES(?,?,?)",
                         [(aid, '2025-12-31', old), (aid, '2026-05-10', new)])
        conn.execute("INSERT INTO transactions(account_id,op_date,kind,amount) VALUES(?,'2026-05-10',?,1000)",
                     (aid, kind))
    today = date(2027, 1, 1)
    april, may, june = [monthly_review(conn, ['abc'], f'2026-{m:02}', today) for m in (4, 5, 6)]
    assert april['net']['end'] == may['net']['prev'] == 1000
    assert may['net']['end'] == june['net']['prev'] == 1000
    assert may['drivers']['withdrawals'] == -1000
    assert may['drivers']['deposits'] == 1000
    assert monthly_review(conn, ['abc'], '2027-04', date(2027, 5, 1))['net']['year_ago'] == 1000
    annual = build_report(conn, ['abc'], 2026, dict(ALL_SETTING_DEFAULTS), today=today)['review']
    assert annual['delta'] == sum(annual['drivers'].values()) == 0


@pytest.mark.parametrize("kind,sign", [('deposit', 1), ('withdrawal', -1), ('income', 1), ('expense', -1)])
def test_fx_only_while_invested(conn, kind, sign):
    conn.execute("INSERT INTO accounts(owner,name,asset_class,currency) VALUES('abc','Actions','bourse','USD')")
    conn.executemany("INSERT INTO fx_rates(ccy,rate_date,rate) VALUES('USD',?,?)",
                     [('2026-03-31', 1), ('2026-04-15', 1.25), ('2026-04-30', 1.1)])
    conn.executemany("INSERT INTO valuations(account_id,val_date,value) VALUES(1,?,?)",
                     [('2026-03-31', 1000), ('2026-04-30', 1000 + sign * 235)])
    conn.executemany("INSERT INTO transactions(account_id,op_date,kind,amount) VALUES(1,?,?,?)",
                     [('2026-04-15', kind, 125), ('2026-04-30', kind, 110)])
    rv = monthly_review(conn, ['abc'], '2026-04', date(2026, 6, 1))
    d = rv['drivers']
    assert d['market'] == d['unexplained'] == 0
    assert d['fx'] == round(1000 / 1.1 - 1000 + sign * (125 / 1.1 - 100), 2)
    assert sum(d.values()) == pytest.approx(rv['net']['delta_m'])
