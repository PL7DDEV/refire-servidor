"""Public player numbers. Identity and invitations keep the authenticated UID."""
import hashlib
import json
import threading
import time
import unicodedata
from urllib.parse import quote
from urllib.error import HTTPError
from pix import bearer, request, read, write

lock = threading.Lock()
expires = 0
players = {}
numbers = {}


def normalize(name):
    return ''.join(c for c in unicodedata.normalize('NFD', name.casefold()) if not unicodedata.combining(c))


def reserve(url, root, auth, uid):
    if uid in numbers:
        return numbers[uid]
    seed = int(hashlib.sha256(uid.encode()).hexdigest(), 16)
    for offset in range(100):
        number = str(1000000 + (seed + offset) % 9000000)
        path = 'playerNumbers/' + number
        doc = read(url + path, auth)
        if not doc:
            try:
                request(url[:-1]+':commit', auth, {'writes':[write(root+path, uid)]})
            except HTTPError as e:
                if e.code not in (409,412):
                    raise
                doc = read(url + path, auth)
                if not doc:
                    raise
        if not doc or json.loads(doc['fields']['data']['stringValue']) == uid:
            numbers[uid] = number
            return number
    raise RuntimeError('No number')


def search(project, uid, msg):
    global expires, players
    root = f'projects/{project}/databases/(default)/documents/'
    url = 'https://firestore.googleapis.com/v1/' + root
    auth = bearer(project)
    if read(url+'bans/'+uid, auth):
        return dict(status='blocked')
    with lock:
        number = reserve(url, root, auth, uid)
        if msg.get('query') is None:
            return dict(status='ok',number=number)
        if time.monotonic() >= expires:
            fresh = {}
            token = ''
            while True:
                page = request(url+'players?mask.fieldPaths=card&pageSize=300'+token,auth)
                for d in page.get('documents',[]):
                    try:
                        card = json.loads(d['fields']['card']['stringValue'])
                        name = card['name']
                        if isinstance(name,str) and name.strip():
                            fresh[d['name'].split('/')[-1]] = (name[:32],d.get('updateTime',''))
                    except (KeyError,ValueError,TypeError):
                        continue
                if not page.get('nextPageToken'):
                    break
                token = '&pageToken='+quote(page['nextPageToken'],safe='')
            players = fresh
            expires = time.monotonic()+45
        q = normalize(str(msg['query'])[:64].strip())
        skip = {uid}
        if isinstance(msg.get('skip'),list):
            skip.update(x for x in msg['skip'][:100] if isinstance(x,str))
        matches = []
        for peer,(name,stamp) in sorted(players.items(),key=lambda x:x[1][1],reverse=True):
            if peer in skip:
                continue
            if q.isdecimal() and len(q)==7:
                seed = int(hashlib.sha256(peer.encode()).hexdigest(),16)
                if (int(q)-1000000-seed)%9000000>=100 or reserve(url,root,auth,peer)!=q:
                    continue
            elif q not in normalize(name) and peer!=msg['query']:
                continue
            matches.append(dict(peer=peer,name=name))
            if len(matches)==15:
                break
        return dict(status='ok',number=number,rows=matches)
