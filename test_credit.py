import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from app import create_app
from model import schedule


class Arithmetic(unittest.TestCase):
    def test_examples(self):
        pay, rows = schedule(12000000, 12, 0)
        self.assertEqual(pay, 1000000)
        self.assertTrue(all(row[4] == 1000000 for row in rows))
        self.assertEqual(sum(r[4] for r in rows) + 120000, 12120000)

    def test_debt_and_interest(self):
        for amount, n, rate in [(12000000,12,1200),(1,360,0),(100,1,10000),
                                (100001,7,0),(99999999999999,360,10000)]:
            with self.subTest(amount=amount,n=n,rate=rate):
                pay, rows = schedule(amount,n,rate)
                self.assertEqual(len(rows), n)
                self.assertEqual(rows[-1][-1], 0)
                self.assertEqual(sum(r[3] for r in rows), amount)
                for month, start, interest, principal, payment, end in rows:
                    self.assertEqual(start-principal, end)
                    self.assertEqual(payment, interest+principal)
                    self.assertGreaterEqual(end, 0)
        _, rows = schedule(12000000,12,1200)
        self.assertEqual(rows[0][2],120000)
        self.assertEqual(rows[0][4],1066185)


class Application(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'test.sqlite3'
        self.app = create_app(self.path)
        self.client = self.app.test_client()
        self.seed()
        self.client.get('/')
        with self.client.session_transaction() as session:
            self.token = session['token']

    def seed(self):
        self.assertEqual(self.app.test_cli_runner().invoke(args=['demo']).exit_code,0)

    def rows(self, sql):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute(sql).fetchall()
        finally:
            conn.close()

    def post(self,url,**data):
        return self.client.post(url,data=dict(data,token=self.token),follow_redirects=True)

    def test_acceptance_and_restart(self):
        self.seed()
        self.assertEqual(self.rows('SELECT count(*) FROM offers'),[(5,)])
        self.post('/compare',amount='120000',months='12')
        self.assertEqual(self.rows('SELECT total FROM results ORDER BY total')[:2],[(12000000,),(12120000,)])
        self.assertEqual(self.rows('SELECT count(*) FROM results'),[(4,)])
        a=self.rows('SELECT month,opening,interest,principal,payment,balance FROM payments WHERE result=1 ORDER BY month')
        b=self.rows('SELECT month,opening,interest,principal,payment,balance FROM payments WHERE result=2 ORDER BY month')
        self.assertEqual(a,b)
        self.post('/offer/1/delete')
        self.seed()
        other=create_app(self.path).test_client()
        self.assertIn('121 200,00',other.get('/comparison/1').get_data(as_text=True))
        self.assertIn('Без процентов',other.get('/schedule/1').get_data(as_text=True))
        self.assertNotIn('Без процентов',other.get('/').get_data(as_text=True))
        self.assertIn('/comparison/1',other.get('/compare').get_data(as_text=True))

    def test_bad_input_and_confirmation(self):
        before=self.rows('SELECT * FROM offers')
        for path in ['/offer/1/edit','/offer/1/delete','/compare']:
            self.assertEqual(self.client.post(path).status_code,400)
        self.client.get('/offer/1/delete')
        self.assertIn('Заполните поле',self.post('/offer/1/edit',rate='101').get_data(as_text=True))
        self.assertEqual(before,self.rows('SELECT * FROM offers'))
        self.post('/compare',amount='NaN',months='361')
        self.assertEqual(self.rows('SELECT count(*) FROM scenarios'),[(0,)])

    def test_catalog_bounds_and_history(self):
        fields=dict(bank='<Банк>',name='Проверка',rate='100',low='1,01',high='1,01',first='360',last='360',fee='0')
        self.post('/offer/new',**fields)
        self.assertIn('&lt;Банк&gt;',self.client.get('/').get_data(as_text=True))
        self.post('/compare',amount='1,01',months='360')
        self.assertEqual(self.rows('SELECT count(*) FROM payments'),[(360,)])
        self.post('/offer/6/edit',**(fields|{'name':'Изменено'}))
        self.assertIn('Проверка',self.client.get('/schedule/1').get_data(as_text=True))
        for low,last in [('2', '360'),('1,01','359')]:
            self.post('/offer/6/edit',**(fields|dict(low=low,last=last)))
        self.assertEqual(self.rows('SELECT name FROM offers WHERE id=6'),[('Изменено',)])
        self.assertIn('Нет предложений',self.post('/compare',amount='1,02',months='360').get_data(as_text=True))


if __name__ == '__main__':
    unittest.main()
