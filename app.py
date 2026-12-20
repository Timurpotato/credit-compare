import os
import re
import secrets
import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

from flask import Flask, abort, g, redirect, render_template, request, session, url_for
from model import schedule

ROOT = Path(__file__).resolve().parent
FIELDS = dict(bank='Банк', name='Название предложения', rate='Годовая ставка, %',
              low='Минимальная сумма, ₽', high='Максимальная сумма, ₽',
              first='Минимальный срок, мес.', last='Максимальный срок, мес.', fee='Разовая комиссия, ₽')
SCENARIO = dict(amount='Сумма кредита, ₽', months='Срок, мес.')
DEMO = [
    ('a', 'Банк Лист', 'Без процентов', 0, 1000000, 30000000, 1, 24, 0),
    ('b', 'Банк Исток', 'С комиссией', 0, 1000000, 30000000, 1, 24, 120000),
    ('c', 'Банк Маяк', 'Равный платёж', 1200, 5000000, 90000000, 6, 60, 0),
    ('d', 'Банк Парус', 'Короткий срок', 850, 2000000, 15000000, 3, 12, 250000),
    ('e', 'Банк Клён', 'Крупная сумма', 1500, 50000000, 300000000, 12, 120, 0),
]


def format_value(value):
    return f'{Decimal(value) / 100:,.2f}'.replace(',', ' ').replace('.', ',')


def validate(fields, form):
    data, errors = {}, {}
    for key in fields:
        raw = form.get(key, '').strip()
        if not raw:
            errors[key] = 'Заполните поле.'
        elif key in ('bank', 'name'):
            if len(raw) > 120:
                errors[key] = 'Допускается до 120 символов.'
            else:
                data[key] = raw
        elif key in ('months', 'first', 'last'):
            if re.fullmatch(r'[0-9]{1,3}', raw) and 1 <= int(raw) <= 360:
                data[key] = int(raw)
            else:
                errors[key] = 'Введите целое число от 1 до 360.'
        elif re.fullmatch(r'[0-9]{1,12}([.,][0-9]{1,2})?', raw):
            value = int(Decimal(raw.replace(',', '.')) * 100)
            if key == 'rate' and value > 10000:
                errors[key] = 'Ставка должна быть от 0 до 100 %.'
            elif key in ('amount', 'low', 'high') and value == 0:
                errors[key] = 'Сумма должна быть положительной.'
            else:
                data[key] = value
        else:
            errors[key] = 'Введите неотрицательное число: до 12 цифр и до двух знаков после запятой.'
    for start, end in [('low', 'high'), ('first', 'last')]:
        if start in data and end in data and data[start] > data[end]:
            errors[end] = 'Максимум должен быть не меньше минимума.'
    return data, errors


def create_app(database=None):
    app = Flask(__name__)
    app.secret_key = os.environ.get('CREDIT_SECRET') or secrets.token_hex(32)
    path = Path(database or os.environ.get('CREDIT_DB') or ROOT / 'instance' / 'credit.sqlite3')
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    try:
        conn.executescript((ROOT / 'schema.sql').read_text(encoding='utf-8'))
    finally:
        conn.close()

    def db():
        if 'db' not in g:
            g.db = sqlite3.connect(path)
            g.db.row_factory = sqlite3.Row
            g.db.execute('PRAGMA foreign_keys=ON')
        return g.db

    @app.teardown_appcontext
    def close_db(error):
        if 'db' in g:
            g.db.close()

    @app.before_request
    def csrf():
        if request.method == 'POST':
            token = request.form.get('token', '')
            if not token.isascii() or not session.get('token') or not secrets.compare_digest(session['token'], token):
                abort(400, 'Обновите страницу и повторите действие.')
        if 'token' not in session:
            session['token'] = secrets.token_urlsafe(32)

    @app.errorhandler(400)
    @app.errorhandler(404)
    def problem(error):
        message = error.description if error.code == 400 else 'Запись не найдена.'
        return render_template('problem.html', message=message), error.code

    app.jinja_env.filters['money'] = format_value

    def one(sql, key):
        record = db().execute(sql, (key,)).fetchone()
        if record is None:
            abort(404)
        return record

    @app.get('/')
    def catalog():
        return render_template('catalog.html', offers=db().execute(
            'SELECT * FROM offers WHERE active=1 ORDER BY bank,name,id').fetchall())

    @app.route('/offer/new', methods=['GET', 'POST'])
    @app.route('/offer/<int:key>/edit', methods=['GET', 'POST'])
    def edit(key=None):
        values, errors = {}, {}
        if key is not None:
            row = one('SELECT * FROM offers WHERE id=? AND active=1', key)
            values = {k: format_value(row[k]).replace(' ', '') if k in ('rate','low','high','fee')
                      else row[k] for k in FIELDS}
        if request.method == 'POST':
            values = request.form
            data, errors = validate(FIELDS, values)
            if not errors:
                with db():
                    if key is None:
                        db().execute('INSERT INTO offers(bank,name,rate,low,high,first,last,fee) VALUES(?,?,?,?,?,?,?,?)', tuple(data.values()))
                    else:
                        changed = db().execute('UPDATE offers SET bank=?,name=?,rate=?,low=?,high=?,first=?,last=?,fee=? WHERE id=? AND active=1', (*data.values(), key))
                        if not changed.rowcount:
                            abort(404)
                return redirect(url_for('catalog'))
        return render_template('edit.html', fields=FIELDS, values=values, errors=errors, key=key)

    @app.route('/offer/<int:key>/delete', methods=['GET', 'POST'])
    def delete(key):
        row = one('SELECT * FROM offers WHERE id=? AND active=1', key)
        if request.method == 'POST':
            with db():
                db().execute('UPDATE offers SET active=0 WHERE id=?', (key,))
            return redirect(url_for('catalog'))
        return render_template('delete.html', row=row)

    @app.route('/compare', methods=['GET','POST'])
    def compare():
        values, errors = {}, {}
        if request.method == 'POST':
            values = request.form
            data, errors = validate(SCENARIO, values)
            if not errors:
                amount, months = data['amount'], data['months']
                with db():
                    key = db().execute('INSERT INTO scenarios(amount,months) VALUES(?,?)', (amount,months)).lastrowid
                    offers = db().execute('SELECT * FROM offers WHERE active=1 AND ? BETWEEN low AND high AND ? BETWEEN first AND last', (amount,months))
                    for offer in offers:
                        regular, rows = schedule(amount, months, offer['rate'])
                        total = sum(row[4] for row in rows) + offer['fee']
                        result = db().execute('INSERT INTO results(scenario,offer,bank,name,rate,fee,regular,total) VALUES(?,?,?,?,?,?,?,?)',
                            (key,offer['id'],offer['bank'],offer['name'],offer['rate'],offer['fee'],regular,total)).lastrowid
                        db().executemany('INSERT INTO payments(result,month,opening,interest,principal,payment,balance) VALUES(?,?,?,?,?,?,?)',
                                         ((result,*row) for row in rows))
                return redirect(url_for('comparison',key=key))
        history = db().execute('SELECT * FROM scenarios ORDER BY id DESC').fetchall()
        return render_template('compare.html', fields=SCENARIO, values=values, errors=errors, history=history)

    @app.get('/comparison/<int:key>')
    def comparison(key):
        scenario = one('SELECT * FROM scenarios WHERE id=?', key)
        results = db().execute('SELECT * FROM results WHERE scenario=? ORDER BY total,bank,name,id', (key,))
        return render_template('results.html', s=scenario, rows=results.fetchall())

    @app.get('/schedule/<int:key>')
    def detail(key):
        result = one('SELECT * FROM results WHERE id=?', key)
        scenario = one('SELECT * FROM scenarios WHERE id=?', result['scenario'])
        rows = db().execute('SELECT * FROM payments WHERE result=? ORDER BY month', (key,)).fetchall()
        return render_template('schedule.html', r=result, s=scenario, rows=rows)

    @app.cli.command('demo')
    def seed():
        with db():
            db().executemany('INSERT INTO offers(demo_key,bank,name,rate,low,high,first,last,fee) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(demo_key) DO NOTHING', DEMO)
        print('Загрузка учебных примеров завершена.')

    return app


if __name__ == '__main__':
    app = create_app()
    if sys.argv[1:] == ['demo']:
        app.cli.main(args=['demo'], prog_name='app.py')
    else:
        app.run(host='127.0.0.1', port=5000)
