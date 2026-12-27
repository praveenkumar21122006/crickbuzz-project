import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

ROOT = os.path.dirname(os.path.dirname(__file__))
SERVER = os.path.join(ROOT, 'server.py')


def http_json(method, url, data=None, token=None, timeout=5):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    body = json.dumps(data).encode() if data is not None else None
    req = Request(url, data=body, headers=headers, method=method)
    try:
        with urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode()
            return resp.status, json.loads(raw) if raw else None
    except HTTPError as e:
        raw = e.read().decode()
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {'raw': raw}
        return e.code, payload


class ServerTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.db_path = os.path.join(cls.tmp.name, 'test.db')
        cls.port = 8765
        env = os.environ.copy()
        env['PORT'] = str(cls.port)
        env['DB_PATH'] = cls.db_path
        env['BALL_INTERVAL'] = '1'
        env['SECRET_KEY'] = 'test-secret'
        cls.proc = subprocess.Popen([sys.executable, SERVER], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        # wait for health
        deadline = time.time() + 8
        last_err = None
        while time.time() < deadline:
            try:
                status, data = http_json('GET', f'http://127.0.0.1:{cls.port}/api/health')
                if status == 200 and data.get('status') == 'ok':
                    return
            except Exception as e:
                last_err = e
            time.sleep(0.2)
        raise RuntimeError(f'Server did not start: {last_err}')

    @classmethod
    def tearDownClass(cls):
        cls.proc.send_signal(signal.SIGTERM)
        try:
            cls.proc.wait(timeout=5)
        except Exception:
            cls.proc.kill()
        cls.tmp.cleanup()

    def auth_user(self, email='fan@example.com', password='password123', name='Fan One'):
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/auth/signup', {'email': email, 'password': password, 'name': name})
        if status == 201:
            return data
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/auth/login', {'email': email, 'password': password})
        self.assertEqual(status, 200)
        return data

    def admin_login(self):
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/auth/login', {'email': 'admin@krikbuzz.com', 'password': 'admin123'})
        self.assertEqual(status, 200)
        return data

    def test_health(self):
        status, data = http_json('GET', f'http://127.0.0.1:{self.port}/api/health')
        self.assertEqual(status, 200)
        self.assertEqual(data, {'status': 'ok'})

    def test_signup_login_contract(self):
        email = f'user{int(time.time()*1000)}@example.com'
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/auth/signup', {'email': email, 'password': 'password123', 'name': 'Test User'})
        self.assertEqual(status, 201)
        self.assertIn('token', data)
        self.assertIn('user', data)
        self.assertEqual(data['user']['email'], email)
        self.assertEqual(data['user']['role'], 'fan')

        status, data2 = http_json('POST', f'http://127.0.0.1:{self.port}/api/auth/login', {'email': email, 'password': 'password123'})
        self.assertEqual(status, 200)
        self.assertIn('token', data2)
        self.assertEqual(data2['user']['email'], email)

    def test_matches_and_balls_contract(self):
        status, data = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches')
        self.assertEqual(status, 200)
        self.assertIn('matches', data)
        ids = [m['id'] for m in data['matches']]
        self.assertIn('demo', ids)

        # wait for at least one ball
        deadline = time.time() + 6
        balls = []
        while time.time() < deadline:
            status, bdata = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches/demo/balls?since=-1')
            self.assertEqual(status, 200)
            self.assertIn('balls', bdata)
            balls = bdata['balls']
            if len(balls) >= 2:
                break
            time.sleep(0.3)
        self.assertGreaterEqual(len(balls), 2)
        seqs = [b['seq'] for b in balls]
        self.assertEqual(seqs, sorted(seqs))
        self.assertTrue(all(isinstance(s, int) for s in seqs))
        # since filter
        mid = seqs[len(seqs)//2]
        status, bdata2 = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches/demo/balls?since={mid}')
        self.assertEqual(status, 200)
        self.assertTrue(all(b['seq'] > mid for b in bdata2['balls']))

    def test_prediction_flow_and_locking(self):
        # use a dedicated match so simulator doesn't interfere
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT OR REPLACE INTO matches(id,title,team_a,team_b,status,current_innings,batting_team,bowling_team,created_at) VALUES('tpred','Test Match','A','B','live',1,'A','B','2026-01-01T00:00:00Z')")
        conn.commit()
        conn.close()

        user = self.auth_user(email='pred@example.com', name='Pred Fan')
        token = user['token']
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/tpred/predictions', {'innings': 1, 'over': 0, 'bucket': '6-10'}, token=token)
        self.assertEqual(status, 201)

        # duplicate
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/tpred/predictions', {'innings': 1, 'over': 0, 'bucket': '0-5'}, token=token)
        self.assertEqual(status, 409)

        # simulate one ball (starts over) as admin
        admin = self.admin_login()['token']
        status, sim = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/tpred/simulate', {'action': 'one'}, token=admin)
        self.assertEqual(status, 200)
        self.assertTrue(sim['ok'])

        # now locked because over started
        user2 = self.auth_user(email='pred2@example.com', name='Pred Fan2')
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/tpred/predictions', {'innings': 1, 'over': 0, 'bucket': '0-5'}, token=user2['token'])
        self.assertEqual(status, 409)
        self.assertIn('locked', data['error'].lower())

        # leaderboard endpoint
        status, lb = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches/tpred/leaderboard')
        self.assertEqual(status, 200)
        self.assertIn('leaderboard', lb)

    def test_chat_rate_limit_and_moderation(self):
        user = self.auth_user(email='chat@example.com', name='Chat Fan')
        token = user['token']
        # moderation
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/demo/chat', {'text': 'you are an idiot'}, token=token)
        self.assertEqual(status, 422)

        # rate limit
        ok_count = 0
        got_429 = False
        for i in range(7):
            status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/demo/chat', {'text': f'hello {i} {time.time()}'}, token=token)
            if status == 201:
                ok_count += 1
            elif status == 429:
                got_429 = True
                break
        self.assertGreaterEqual(ok_count, 5)
        self.assertTrue(got_429)

    def test_ask_endpoint_grounded(self):
        # ensure some balls exist
        time.sleep(1.5)
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/demo/ask', {'question': 'What is the current score?'})
        self.assertEqual(status, 200)
        self.assertIn('answer', data)
        self.assertTrue(len(data['answer']) > 5)
        # should include a slash score or 'score'
        self.assertTrue('/' in data['answer'] or 'score' in data['answer'].lower())

        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/demo/ask', {'question': 'Who won the world cup in 1999?'})
        self.assertEqual(status, 200)
        ans = data['answer'].lower()
        self.assertTrue(("can't answer" in ans) or ('cannot answer' in ans) or ('available match data' in ans) or ('score' in ans))

    def test_simulate_admin_only(self):
        user = self.auth_user(email='normal@example.com', name='Normal')
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/demo/simulate', {'action': 'one'}, token=user['token'])
        self.assertEqual(status, 403)

    def test_scorecard_and_insights(self):
        # wait for at least a couple of balls so the scorecard has content
        deadline = time.time() + 6
        sc = None
        while time.time() < deadline:
            status, sc = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches/demo/scorecard')
            self.assertEqual(status, 200)
            if sc.get('innings') and len(sc['innings'][-1]['overByOver']) >= 1:
                break
            time.sleep(0.3)
        self.assertEqual(sc['matchId'], 'demo')
        self.assertIn('state', sc)
        self.assertTrue(sc['innings'])
        inn = sc['innings'][-1]
        for key in ('battingTeam', 'bowlingTeam', 'runs', 'wickets', 'overs', 'runRate', 'batting', 'bowling', 'overByOver'):
            self.assertIn(key, inn)
        self.assertTrue(inn['batting'])
        bat = inn['batting'][0]
        for key in ('name', 'runs', 'balls', 'fours', 'sixes', 'strikeRate', 'out'):
            self.assertIn(key, bat)
        self.assertTrue(inn['bowling'])
        bowl = inn['bowling'][0]
        for key in ('name', 'balls', 'runs', 'wickets', 'overs', 'economy'):
            self.assertIn(key, bowl)
        # scorecard totals agree with the live state
        self.assertEqual(inn['runs'], sc['state']['totalRuns'])
        self.assertEqual(inn['wickets'], sc['state']['totalWickets'])

        status, ins = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches/demo/insights')
        self.assertEqual(status, 200)
        self.assertEqual(ins['matchId'], 'demo')
        tags = [s['tag'] for s in ins['stories']]
        self.assertIn('Match snapshot', tags)
        self.assertTrue(all(s.get('title') and s.get('body') for s in ins['stories']))

        status, missing = http_json('GET', f'http://127.0.0.1:{self.port}/api/matches/nope/scorecard')
        self.assertEqual(status, 404)

    def test_contact_endpoint(self):
        status, data = http_json('POST', f'http://127.0.0.1:{self.port}/api/contact', {
            'name': 'Test Fan', 'email': 'fan@example.com', 'message': 'Love the live match centre!',
        })
        self.assertEqual(status, 201)
        self.assertTrue(data.get('ok'))
        # validation
        status, _ = http_json('POST', f'http://127.0.0.1:{self.port}/api/contact', {'name': 'T', 'email': 'nope', 'message': 'hello there'})
        self.assertEqual(status, 400)
        status, _ = http_json('POST', f'http://127.0.0.1:{self.port}/api/contact', {'name': 'T', 'email': 't@example.com', 'message': 'hi'})
        self.assertEqual(status, 400)
        conn = sqlite3.connect(self.db_path)
        count = conn.execute("SELECT COUNT(*) FROM contact_messages WHERE email='fan@example.com'").fetchone()[0]
        conn.close()
        self.assertGreaterEqual(count, 1)

    def test_profile_stats_endpoint(self):
        status, data = http_json('GET', f'http://127.0.0.1:{self.port}/api/me/stats')
        self.assertEqual(status, 401)

        user = self.auth_user(email='profile@example.com', name='Profile Fan')
        token = user['token']
        conn = sqlite3.connect(self.db_path)
        conn.execute("INSERT OR REPLACE INTO matches(id,title,team_a,team_b,status,current_innings,batting_team,bowling_team,created_at) VALUES('tprof','Profile Match','A','B','live',1,'A','B','2026-01-01T00:00:00Z')")
        conn.commit()
        conn.close()
        status, _ = http_json('POST', f'http://127.0.0.1:{self.port}/api/matches/tprof/predictions', {'innings': 1, 'over': 0, 'bucket': '0-5'}, token=token)
        self.assertEqual(status, 201)
        status, stats = http_json('GET', f'http://127.0.0.1:{self.port}/api/me/stats', token=token)
        self.assertEqual(status, 200)
        self.assertEqual(stats['user']['email'], 'profile@example.com')
        self.assertEqual(stats['totals']['predictions'], 1)
        self.assertEqual(stats['totals']['pending'], 1)
        self.assertTrue(any(m['matchId'] == 'tprof' and m['rank'] == 1 for m in stats['matches']))
        self.assertTrue(any(r['matchId'] == 'tprof' and r['bucket'] == '0-5' for r in stats['recent']))

    def test_full_site_pages(self):
        pages = {
            '/': 'Every ball.',
            '/match.html': 'match centre',
            '/leaderboard.html': 'Leaderboard',
            '/stats': 'Match stats',
            '/insights': 'Insights',
            '/how-it-works': 'How Krikbuzz',
            '/about': 'About Krikbuzz',
            '/profile': 'Profile',
        }
        for path, needle in pages.items():
            with urlopen(f'http://127.0.0.1:{self.port}{path}', timeout=5) as resp:
                self.assertEqual(resp.status, 200, path)
                html = resp.read().decode()
                self.assertIn(needle.lower(), html.lower(), path)
        # clean URL + query string
        with urlopen(f'http://127.0.0.1:{self.port}/leaderboard?match=demo', timeout=5) as resp:
            self.assertEqual(resp.status, 200)
        # missing static asset is a 404, not the home page
        try:
            urlopen(f'http://127.0.0.1:{self.port}/no-such-file.js', timeout=5)
            self.fail('expected 404')
        except HTTPError as e:
            self.assertEqual(e.code, 404)


if __name__ == '__main__':
    unittest.main()
