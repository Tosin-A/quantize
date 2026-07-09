import datetime
import os
import os.path
import time

import requests
from flask import Flask, jsonify
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = [
    'https://www.googleapis.com/auth/calendar.readonly',
    'https://www.googleapis.com/auth/gmail.readonly',
]

# Anchor credential files to this script's folder so the server
# works no matter which directory it is started from.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CREDENTIALS_FILE = os.path.join(BASE_DIR, 'credentials.json')
TOKEN_FILE = os.path.join(BASE_DIR, 'token.json')

def load_env():
    """Load KEY=VALUE pairs from a git-ignored .env next to this script."""
    env_path = os.path.join(BASE_DIR, '.env')
    if os.path.exists(env_path):
        with open(env_path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ.setdefault(key.strip(), value.strip())


load_env()

app = Flask(__name__)

# ---- OANDA market data (practice host for 101-* account ids) ----

OANDA_HOST = 'https://api-fxpractice.oanda.com'
MARKET_INSTRUMENTS = ['GBP_USD', 'EUR_USD', 'XAU_USD']
MARKETS_CACHE_SECS = 60

_markets_cache = {'ts': 0.0, 'data': None}


def oanda_get(path):
    response = requests.get(
        OANDA_HOST + path,
        headers={'Authorization': f"Bearer {os.environ['OANDA_API_TOKEN']}"},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()


def fetch_markets():
    account = os.environ['OANDA_ACCOUNT_ID']
    instruments = ','.join(MARKET_INSTRUMENTS)
    pricing = oanda_get(f'/v3/accounts/{account}/pricing?instruments={instruments}')

    out = []
    for price in pricing.get('prices', []):
        instrument = price['instrument']
        mid = (float(price['closeoutBid']) + float(price['closeoutAsk'])) / 2

        raw = oanda_get(
            f'/v3/instruments/{instrument}/candles'
            '?granularity=M30&count=48&price=M'
        )['candles']
        ohlc = [
            [float(c['mid']['o']), float(c['mid']['h']),
             float(c['mid']['l']), float(c['mid']['c'])]
            for c in raw if c['complete']
        ]
        base = ohlc[0][0] if ohlc else mid

        out.append({
            'symbol': instrument.replace('_', '/'),
            'price': mid,
            'changePct': (mid - base) / base * 100 if base else 0.0,
            'candles': ohlc,
            'tradeable': price.get('tradeable', True),
        })
    return out


# ---- Gmail (read-only metadata: sender + subject, never bodies) ----

MAIL_CACHE_SECS = 90
MAIL_SCAN_LIMIT = 20   # unread messages scored per refresh
MAIL_SHOW = 3          # top-ranked messages shown on the mirror

MAIL_HOT_SUBJECTS = [
    'urgent', 'action required', 'action needed', 'invoice', 'payment',
    'interview', 'offer', 'security alert', 'verify', 'appointment',
    'deadline', 'reminder', 'confirm', 'overdue', 'delivery', 'refund',
]
MAIL_NOISE_SENDERS = ['no-reply', 'noreply', 'newsletter', 'marketing', 'donotreply']

_mail_cache = {'ts': 0.0, 'data': None}


def score_message(msg, headers):
    """Rank an unread message by how much it deserves mirror space."""
    labels = set(msg.get('labelIds', []))
    sender = headers.get('From', '').lower()
    subject = headers.get('Subject', '').lower()

    score = 0.0
    if 'IMPORTANT' in labels:            # Gmail's own priority-inbox ML
        score += 3.0
    if 'STARRED' in labels:
        score += 3.0
    if 'CATEGORY_PERSONAL' in labels:    # primary tab, usually humans
        score += 2.0
    if labels & {'CATEGORY_PROMOTIONS', 'CATEGORY_SOCIAL', 'CATEGORY_FORUMS'}:
        score -= 2.0
    if any(noise in sender for noise in MAIL_NOISE_SENDERS):
        score -= 1.5
    if any(hot in subject for hot in MAIL_HOT_SUBJECTS):
        score += 2.0

    # fresh mail gets up to +1.5, decaying over 24h
    age_hours = (time.time() * 1000 - int(msg.get('internalDate', 0))) / 3_600_000
    score += max(0.0, 1.5 - age_hours / 16)

    return score


def fetch_mail():
    service = build('gmail', 'v1', credentials=get_credentials())

    inbox = service.users().labels().get(userId='me', id='INBOX').execute()
    unread = inbox.get('messagesUnread', 0)

    listing = service.users().messages().list(
        userId='me', labelIds=['INBOX', 'UNREAD'],
        maxResults=MAIL_SCAN_LIMIT,
    ).execute()

    scored = []
    for ref in listing.get('messages', []):
        msg = service.users().messages().get(
            userId='me', id=ref['id'], format='metadata',
            metadataHeaders=['From', 'Subject'],
        ).execute()
        headers = {h['name']: h['value'] for h in msg['payload'].get('headers', [])}
        sender = headers.get('From', '')
        # "Display Name <address>" → Display Name
        sender = sender.split('<')[0].strip().strip('"') or sender
        scored.append((score_message(msg, headers), ref.get('threadId'), {
            'from': sender,
            'subject': headers.get('Subject', '(no subject)'),
        }))

    scored.sort(key=lambda item: item[0], reverse=True)

    # one entry per conversation — keep each thread's best-scoring message
    messages, seen_threads = [], set()
    for _, thread_id, message in scored:
        if thread_id in seen_threads:
            continue
        seen_threads.add(thread_id)
        messages.append(message)
        if len(messages) == MAIL_SHOW:
            break

    return {'unread': unread, 'messages': messages}


@app.route('/mail')
def mail():
    now = time.time()
    if _mail_cache['data'] is not None and now - _mail_cache['ts'] < MAIL_CACHE_SECS:
        return jsonify(_mail_cache['data'])

    data = fetch_mail()
    _mail_cache['ts'] = now
    _mail_cache['data'] = data
    return jsonify(data)


@app.route('/markets')
def markets():
    now = time.time()
    if _markets_cache['data'] is not None and now - _markets_cache['ts'] < MARKETS_CACHE_SECS:
        return jsonify(_markets_cache['data'])

    data = fetch_markets()
    _markets_cache['ts'] = now
    _markets_cache['data'] = data
    return jsonify(data)


def get_credentials():
    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, 'w') as token:
            token.write(creds.to_json())

    return creds


def fetch_events():
    service = build('calendar', 'v3', credentials=get_credentials())

    now = datetime.datetime.now(datetime.timezone.utc).isoformat()

    events_result = service.events().list(
        calendarId='primary',
        timeMin=now,
        maxResults=5,
        singleEvents=True,
        orderBy='startTime'
    ).execute()

    events = events_result.get('items', [])

    return [
        {
            "time": event['start'].get('dateTime', event['start'].get('date')),
            "title": event['summary']
        }
        for event in events
    ]


@app.route('/calendar')
def calendar():
    return jsonify(fetch_events())


if __name__ == '__main__':
    app.run(port=5000)
