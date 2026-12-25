"""Twiggy Genie: standard-library commerce API and Streamable HTTP MCP server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json, os, secrets, sqlite3, time, re, math, uuid, hashlib
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get('TWIGGY_DB', ROOT / 'twiggy.sqlite3'))
RESTAURANTS = {x['id']: x for x in json.loads((ROOT/'restaurants.json').read_text(encoding='utf-8'))}
DISHES = {x['id']: x for x in json.loads((ROOT/'dishes.json').read_text(encoding='utf-8'))}
BY_RESTAURANT = {}
for dish in DISHES.values(): BY_RESTAURANT.setdefault(dish['restaurant_id'], []).append(dish)
CITY_CENTERS = {}
for city in {r['city'] for r in RESTAURANTS.values()}:
    matches=[r for r in RESTAURANTS.values() if r['city']==city]
    CITY_CENTERS[city]=(sum(r['lat'] for r in matches)/len(matches),sum(r['lng'] for r in matches)/len(matches))
CONFIRM_TTL = 600
PENDING_BUDGET = {}

def connect():
    c=sqlite3.connect(DB); c.row_factory=sqlite3.Row; return c
def init():
    with connect() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, token TEXT UNIQUE, email TEXT, password TEXT, city TEXT, diet TEXT, allergens TEXT, budget INTEGER, address TEXT, lat REAL, lng REAL);
        CREATE TABLE IF NOT EXISTS carts(user_id TEXT, dish_id TEXT, quantity INTEGER, PRIMARY KEY(user_id,dish_id));
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,user_id TEXT,items TEXT,total INTEGER,status TEXT,created REAL);
        CREATE TABLE IF NOT EXISTS confirmations(id TEXT PRIMARY KEY,user_id TEXT,cart TEXT,total INTEGER,expires REAL,used INTEGER DEFAULT 0);''')
        columns={row['name'] for row in c.execute('PRAGMA table_info(users)').fetchall()}
        if 'lat' not in columns: c.execute('ALTER TABLE users ADD COLUMN lat REAL')
        if 'lng' not in columns: c.execute('ALTER TABLE users ADD COLUMN lng REAL')
def new_user(profile):
    token=secrets.token_urlsafe(32); uid=uuid.uuid4().hex
    with connect() as c:
        c.execute('INSERT INTO users VALUES(?,?,?,?,?,?,?,?,?,?,?)',(uid,token,None,None,profile.get('city','Bengaluru'),profile.get('diet','veg'),json.dumps(profile.get('allergens',[])),int(profile.get('budget',500)),profile.get('address',''),profile.get('lat'),profile.get('lng')))
    return token
def password_hash(password,salt=None):
    salt=salt or secrets.token_hex(16)
    digest=hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),240000).hex()
    return salt+'$'+digest
def user_for(token):
    if not token: return None
    with connect() as c: return c.execute('SELECT * FROM users WHERE token=?',(token,)).fetchone()
def profile(u): return dict(id=u['id'],city=u['city'],diet=u['diet'],allergens=json.loads(u['allergens']),budget=u['budget'],address=u['address'],lat=u['lat'],lng=u['lng'])
def ok_diet(d,p):
    diet=p['diet']; t=d['veg_type']
    return (diet=='veg' and t=='veg') or (diet=='jain' and t=='veg' and d['jain_friendly']) or (diet=='eggetarian' and t in ('veg','egg')) or (diet=='nonveg')
def safe(d,p): return ok_diet(d,p) and not ({a.lower() for a in p['allergens']} & {a.lower() for a in d.get('allergens',[])})
def distance_km(r,p):
    # Use explicit coordinates when supplied; otherwise route from the city-center proxy.
    center=CITY_CENTERS.get(p.get('city'),(r['lat'],r['lng']))
    lat=float(p['lat'] if p.get('lat') is not None else center[0])
    lng=float(p['lng'] if p.get('lng') is not None else center[1])
    a,b=math.radians(lat),math.radians(r['lat']); da=math.radians(r['lat']-lat); db=math.radians(r['lng']-lng)
    h=math.sin(da/2)**2+math.cos(a)*math.cos(b)*math.sin(db/2)**2
    return 6371*2*math.atan2(math.sqrt(h),math.sqrt(1-h))
def eta(d,r,p): return int(d['prep_minutes'] + math.ceil(distance_km(r,p)*2.2))
def cart_rows(uid,p=None):
    if p is None:
        with connect() as c: row=c.execute('SELECT * FROM users WHERE id=?',(uid,)).fetchone()
        p=profile(row)
    with connect() as c: rows=c.execute('SELECT dish_id,quantity FROM carts WHERE user_id=?',(uid,)).fetchall()
    out=[]
    for row in rows:
        d=DISHES[row['dish_id']]; r=RESTAURANTS[d['restaurant_id']]
        out.append({'dish':d,'restaurant':r,'quantity':row['quantity'],'line_total':d['price']*row['quantity'],'eta_minutes':eta(d,r,p)})
    return out
def tool(name,args,u):
    p=profile(u)
    if name=='search_restaurants':
        city=args.get('city',p['city']); cuisine=args.get('cuisine'); min_rating=float(args.get('min_rating',0)); min_price=args.get('min_price'); max_price=args.get('max_price'); max_eta=args.get('max_eta_minutes'); veg_only=args.get('veg_only',False)
        found=[]
        for rid,r in RESTAURANTS.items():
            if r['city'].lower()!=str(city).lower() or not r['is_open'] or (cuisine and cuisine.lower() not in r['cuisine'].lower()) or r['rating']<min_rating: continue
            ds=[d for d in BY_RESTAURANT[rid] if safe(d,p) and (not veg_only or d['veg_type']=='veg') and (min_price is None or d['price']>=min_price) and (max_price is None or d['price']<=max_price) and (max_eta is None or eta(d,r,p)<=max_eta)]
            if ds: found.append({'id':rid,'name':r['name'],'city':r['city'],'cuisine':r['cuisine'],'rating':r['rating'],'is_open':r['is_open'],'description':r['description'],'matching_dishes':len(ds),'min_price':min(d['price'] for d in ds),'min_eta_minutes':min(eta(d,r,p) for d in ds)})
        return found[:30]
    if name=='get_menu':
        rid=args['restaurant_id']; r=RESTAURANTS.get(rid)
        if not r: raise ValueError('Unknown restaurant')
        return {'restaurant':{k:r[k] for k in ('id','name','city','cuisine','rating','is_open')},'dishes':[d for d in BY_RESTAURANT[rid] if safe(d,p)]}
    if name=='add_to_cart':
        d=DISHES.get(args['dish_id']); qty=max(1,min(20,int(args.get('quantity',1))))
        if not d: raise ValueError('Unknown dish')
        r=RESTAURANTS[d['restaurant_id']]
        if not r['is_open']: raise ValueError('Restaurant is closed')
        if not safe(d,p): raise ValueError('Blocked by your diet or allergen profile')
        with connect() as c: c.execute('INSERT INTO carts VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=quantity+excluded.quantity',(u['id'],d['id'],qty))
        return {'added':d['id'],'quantity':qty,'cart':tool('view_cart',{},u)}
    if name=='view_cart':
        rows=cart_rows(u['id'],p); return {'items':[{'dish_id':x['dish']['id'],'name':x['dish']['name'],'restaurant':x['restaurant']['name'],'quantity':x['quantity'],'unit_price':x['dish']['price'],'line_total':x['line_total'],'eta_minutes':x['eta_minutes']} for x in rows],'total':sum(x['line_total'] for x in rows)}
    if name=='preview_order':
        rows=cart_rows(u['id']);
        if not rows: raise ValueError('Cart is empty')
        for x in rows:
            if not x['restaurant']['is_open'] or not safe(x['dish'],p): raise ValueError('Cart no longer satisfies restaurant or profile constraints')
        total=sum(x['line_total'] for x in rows)
        if total>2000 and args.get('budget_acknowledged') is not True: raise ValueError('Total is above ₹2,000; explicit budget_acknowledged=true is required')
        cid=secrets.token_urlsafe(24); snapshot=json.dumps([(x['dish']['id'],x['quantity']) for x in rows])
        with connect() as c: c.execute('INSERT INTO confirmations VALUES(?,?,?,?,?,0)',(cid,u['id'],snapshot,total,time.time()+CONFIRM_TTL))
        return {'confirmation_id':cid,'expires_in_seconds':CONFIRM_TTL,'items':tool('view_cart',{},u)['items'],'total':total,'requires_user_yes':True}
    if name=='place_order':
        cid=args['confirmation_id']
        with connect() as c:
            row=c.execute('SELECT * FROM confirmations WHERE id=? AND user_id=?',(cid,u['id'])).fetchone()
            if not row or row['used'] or row['expires']<time.time(): raise ValueError('Confirmation id is invalid, expired, or already used')
            current=[[x['dish']['id'],x['quantity']] for x in cart_rows(u['id'])]
            if current!=json.loads(row['cart']): raise ValueError('Cart changed after preview; preview again')
            for did,_ in current:
                if not safe(DISHES[did],p) or not RESTAURANTS[DISHES[did]['restaurant_id']]['is_open']: raise ValueError('Cart is no longer orderable')
            oid='O'+uuid.uuid4().hex[:12].upper(); c.execute('INSERT INTO orders VALUES(?,?,?,?,?,?)',(oid,u['id'],row['cart'],row['total'],'PLACED',time.time())); c.execute('UPDATE confirmations SET used=1 WHERE id=?',(cid,)); c.execute('DELETE FROM carts WHERE user_id=?',(u['id'],))
        return {'order_id':oid,'status':'PLACED','total':row['total']}
    if name=='track_order':
        with connect() as c: o=c.execute('SELECT * FROM orders WHERE id=? AND user_id=?',(args['order_id'],u['id'])).fetchone()
        if not o: raise ValueError('Order not found')
        if o['status']=='CANCELLED': return {'order_id':o['id'],'status':'CANCELLED','items':json.loads(o['items'])}
        # Simulator advances one lifecycle stage per elapsed 8-second interval.
        states=['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED']; stage=min(4,int((time.time()-o['created'])//8)); status=states[stage]
        with connect() as c: c.execute('UPDATE orders SET status=? WHERE id=?',(status,o['id']))
        return {'order_id':o['id'],'status':status,'items':json.loads(o['items'])}
    if name=='cancel_order':
        with connect() as c:
            o=c.execute('SELECT * FROM orders WHERE id=? AND user_id=?',(args['order_id'],u['id'])).fetchone()
            if not o: raise ValueError('Order not found')
            states=['PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED']; current=states[min(4,int((time.time()-o['created'])//8))]
            if o['status']=='CANCELLED' or current not in ('PLACED','ACCEPTED'): raise ValueError('Order can no longer be cancelled')
            c.execute("UPDATE orders SET status='CANCELLED' WHERE id=?",(o['id'],))
            for dish_id,quantity in json.loads(o['items']):
                c.execute('INSERT INTO carts VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=quantity+excluded.quantity',(u['id'],dish_id,quantity))
        return {'order_id':o['id'],'status':'CANCELLED'}
    raise ValueError('Unknown tool')

TOOLS=[
('search_restaurants','Search open restaurants and safe matching dishes in the user city.',{'city':'string?','cuisine':'string?','veg_only':'boolean?','min_price':'number?','max_price':'number?','min_rating':'number?','max_eta_minutes':'integer?'}),
('get_menu','Get a restaurant menu filtered against user diet and allergens.',{'restaurant_id':'string'}),
('add_to_cart','Add a safe dish to the authenticated user cart.',{'dish_id':'string','quantity':'integer?'}),
('view_cart','View the authenticated user cart.',{}),
('preview_order','Create a short-lived confirmation id after validating the cart.',{'budget_acknowledged':'boolean?'}),
('place_order','Place an order using a valid unused preview confirmation id.',{'confirmation_id':'string'}),
('track_order','Read simulated order lifecycle status.',{'order_id':'string'}),
('cancel_order','Cancel an eligible order.',{'order_id':'string'})]
def schema(props):
    typ={'string':'string','integer':'integer','number':'number','boolean':'boolean'}
    required=[k for k,v in props.items() if not v.endswith('?')]
    return {'type':'object','properties':{k:{'type':typ[v.rstrip('?')]} for k,v in props.items()},'required':required,'additionalProperties':False}

def answer(text,u):
    """Small deterministic Genie; all writes still pass through tool guardrails."""
    t=text.lower(); trace=[]
    if any(w in t for w in ('yes','confirm','place it','order now')):
        pending=PENDING_BUDGET.pop(u['id'],None)
        if pending:
            if pending['action']=='add':
                added=tool('add_to_cart',{'dish_id':pending['dish_id'],'quantity':pending['quantity']},u); trace.append({'tool':'add_to_cart','result':added})
            elif pending['action']=='quantity':
                with connect() as c: c.execute('UPDATE carts SET quantity=? WHERE user_id=? AND dish_id=?',(pending['quantity'],u['id'],pending['dish_id']))
            elif pending['action']=='swap':
                with connect() as c:
                    c.execute('DELETE FROM carts WHERE user_id=? AND dish_id=?',(u['id'],pending['old_id']))
                    c.execute('INSERT INTO carts VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=quantity+excluded.quantity',(u['id'],pending['new_id'],pending['quantity']))
            cart=tool('view_cart',{},u); trace.append({'tool':'view_cart','result':cart})
            return {'reply':f"Added the requested items after your budget approval. Cart total ₹{cart['total']}. Review the cart and use Preview order when ready.",'trace':trace,'cart':cart,'budget_acknowledged':True}
        # confirmation id must have been explicitly carried by the chat client; never infer it here.
        return {'reply':'Your cart is ready. Use the visible confirmation id from the preview to place it.','trace':trace}
    word_qty=re.search(r'\b(two|three|four)\b',t)
    qty={'two':2,'three':3,'four':4}.get(word_qty.group(1),1) if word_qty else 1
    if not word_qty:
        for match in re.finditer(r'\b\d+\b',t):
            before=t[max(0,match.start()-12):match.start()]; after=t[match.end():match.end()+16]
            if re.search(r'(?:under|below|within|in)\s*$',before) or re.match(r'\s*(?:minutes?|₹)',after): continue
            if re.match(r'\s+[a-z]',after): qty=int(match.group()); break
    maxprice=re.search(r'(?:under|below|within)\s*₹?\s*(\d+)',t); etam=re.search(r'\b(?:in|within)\s*(\d+)\s*minutes?\b',t); spicy=('spicy' in t)
    requested=[]
    for phrase in ('egg fried rice','chicken biryani','prawn curry','paneer biryani','biryani','prawn','chicken','paneer'):
        if phrase in t: requested.append(phrase)
    cuisine='dessert' if 'dessert' in t else next((c for c in ('chinese','south indian','north indian','italian','mexican','thai','continental') if c in t),None)
    cart_now=tool('view_cart',{},u)
    if t.strip() in ('make it two','make that two','make it 2','make that 2') and not cart_now['items']:
        return {'reply':'What would you like two of? Tell me a dish or cuisine and I’ll find a safe option.','trace':[],'clarification':True}
    if t.strip() in ('make it two','make that two','make it 2','make that 2') and cart_now['items']:
        row=cart_rows(u['id'])[0]; total=cart_now['total']-row['line_total']+2*row['dish']['price']
        if total>2000:
            PENDING_BUDGET[u['id']]={'action':'quantity','dish_id':row['dish']['id'],'quantity':2}
            return {'reply':f"Changing that to two would bring the cart to ₹{total}, above ₹2,000. Would you like me to continue?",'trace':[],'budget_confirmation_required':True}
        with connect() as c: c.execute('UPDATE carts SET quantity=2 WHERE user_id=? AND dish_id=?',(u['id'],row['dish']['id']))
        cart=tool('view_cart',{},u)
        return {'reply':f"Updated {row['dish']['name']} to quantity two. Cart total ₹{cart['total']}. Please review it before ordering.",'trace':[{'tool':'view_cart','result':cart}],'cart':cart}
    swap=re.search(r'(?:swap|replace)\s+(?:the\s+)?([a-z ]+?)\s+(?:for|with)\s+(?:something\s+)?(?:less spicy|milder)',t)
    if swap:
        needle=swap.group(1).strip(); rows=cart_rows(u['id']); old=next((x for x in rows if needle in x['dish']['name'].lower()),None)
        if not old: return {'reply':f"I couldn’t find {needle} in your cart. Which item should I change?",'trace':[],'clarification':True}
        candidates=[d for d in BY_RESTAURANT[old['restaurant']['id']] if d['id']!=old['dish']['id'] and safe(d,profile(u)) and d['spice_level']<old['dish']['spice_level']]
        if not candidates: return {'reply':'I couldn’t find a milder safe dish at that restaurant. Would you like me to search another restaurant?','trace':[],'clarification':True}
        replacement=sorted(candidates,key=lambda d:(d['spice_level'],d['price']))[0]
        total=cart_now['total']-old['line_total']+replacement['price']*old['quantity']
        if total>2000:
            PENDING_BUDGET[u['id']]={'action':'swap','old_id':old['dish']['id'],'new_id':replacement['id'],'quantity':old['quantity']}
            return {'reply':f"The milder replacement would bring the cart to ₹{total}, above ₹2,000. Would you like me to continue?",'trace':[],'budget_confirmation_required':True}
        with connect() as c:
            c.execute('DELETE FROM carts WHERE user_id=? AND dish_id=?',(u['id'],old['dish']['id']))
            c.execute('INSERT INTO carts VALUES(?,?,?) ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=quantity+excluded.quantity',(u['id'],replacement['id'],old['quantity']))
        cart=tool('view_cart',{},u)
        return {'reply':f"Swapped {old['dish']['name']} for milder {replacement['name']}. Cart total ₹{cart['total']}. Please review it before ordering.",'trace':[{'tool':'view_cart','result':cart}],'cart':cart}
    if t.strip() in ('something nice','surprise me','anything','anything good','food please'):
        return {'reply':'What cuisine or dish are you in the mood for, and do you have a price or delivery-time limit?','trace':[],'clarification':True}
    if any(w in t for w in ('cart','preview','checkout')):
        result=tool('view_cart',{},u); trace.append({'tool':'view_cart','result':result})
        return {'reply':f"Cart total ₹{result['total']}. Please review the cart and say yes to continue.",'trace':trace,'cart':result}
    found=tool('search_restaurants',{'max_price':int(maxprice.group(1)) if maxprice else None,'max_eta_minutes':int(etam.group(1)) if etam else None},u); trace.append({'tool':'search_restaurants','result':found[:5]})
    options=[]
    for r in found:
        if cuisine and cuisine not in r['cuisine'].lower(): continue
        for d in BY_RESTAURANT[r['id']]:
            if requested and not any(phrase in d['name'].lower() for phrase in requested): continue
            if not safe(d,profile(u)) or (maxprice and d['price']>int(maxprice.group(1))) or (etam and eta(d,RESTAURANTS[r['id']],profile(u))>int(etam.group(1))) or (spicy and d['spice_level']<3): continue
            options.append((d,r))
    if not options:
        return {'reply':'I could not find an open dish matching your profile and limits. Would you like to relax the price or delivery-time limit?','trace':trace,'clarification':True}
    within_budget=[x for x in options if x[0]['price']*qty<=profile(u)['budget']]
    if within_budget: options=within_budget
    d,r=sorted(options,key=lambda x:(-x[0]['rating'],x[0]['price']))[0]
    if d['price']*qty>profile(u)['budget']:
        PENDING_BUDGET[u['id']]={'action':'add','dish_id':d['id'],'quantity':qty}
        if d['price']*qty>2000: message=f"That would cost ₹{d['price']*qty}, above ₹2,000. Would you like me to continue?"
        else: message=f"I couldn’t find an option within your ₹{profile(u)['budget']} budget. This would cost ₹{d['price']*qty}. Would you like me to continue?"
        return {'reply':message,'trace':trace,'budget_confirmation_required':True}
    res=tool('add_to_cart',{'dish_id':d['id'],'quantity':qty},u); trace.append({'tool':'add_to_cart','result':res})
    cart=tool('view_cart',{},u); trace.append({'tool':'view_cart','result':cart})
    return {'reply':f"Added {qty} × {d['name']} from {r['name']} (₹{d['price']} each). Cart total ₹{cart['total']}. Please review and say yes when you want an order preview.",'trace':trace,'cart':cart}

class Handler(BaseHTTPRequestHandler):
    protocol_version='HTTP/1.1'
    def sendj(self,obj,code=200,headers=None):
        b=json.dumps(obj,ensure_ascii=False).encode(); self.send_response(code); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Content-Length',str(len(b))); self.send_header('Access-Control-Allow-Origin','*'); self.send_header('Access-Control-Allow-Headers','Authorization,Content-Type'); self.send_header('Access-Control-Allow-Methods','GET,POST,OPTIONS');
        for k,v in (headers or {}).items(): self.send_header(k,v)
        self.end_headers(); self.wfile.write(b)
    def sendempty(self,code=202):
        self.send_response(code); self.send_header('Access-Control-Allow-Origin','*'); self.send_header('Content-Length','0'); self.end_headers()
    def body(self): return json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
    def auth(self): return user_for(self.headers.get('Authorization','').removeprefix('Bearer ').strip())
    def do_OPTIONS(self): self.sendempty(204)
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/':
            html=(ROOT/'index.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Content-Length',str(len(html))); self.end_headers(); self.wfile.write(html); return
        if path=='/health': return self.sendj({'ok':True,'restaurants':len(RESTAURANTS),'dishes':len(DISHES)})
        return self.sendj({'error':'not found'},404)
    def do_POST(self):
        path=urlparse(self.path).path
        try:
            data=self.body()
            if path=='/api/eval/token': return self.sendj({'token':new_user(data)})
            if path=='/api/auth/signup':
                email=data.get('email','').strip().lower(); password=data.get('password','')
                if not email or len(password)<8: return self.sendj({'error':'Email and password (8+ chars) required'},400)
                token=new_user({**data.get('profile',{}),'address':data.get('address','')})
                with connect() as c: c.execute('UPDATE users SET email=?,password=? WHERE token=?',(email,password_hash(password),token))
                return self.sendj({'token':token})
            if path=='/api/auth/login':
                with connect() as c: u=c.execute('SELECT token,password FROM users WHERE email=?',(data.get('email','').lower(),)).fetchone()
                valid=False
                if u and u['password'] and '$' in u['password']:
                    salt,expected=u['password'].split('$',1); valid=secrets.compare_digest(password_hash(data.get('password',''),salt).split('$',1)[1],expected)
                return self.sendj({'token':u['token']} if valid else {'error':'Invalid credentials'},200 if valid else 401)
            u=self.auth()
            if not u: return self.sendj({'error':'Bearer token required'},401)
            if path=='/api/profile':
                with connect() as c:
                    c.execute('UPDATE users SET city=?,diet=?,allergens=?,budget=?,address=?,lat=?,lng=? WHERE id=?',(data.get('city',u['city']),data.get('diet',u['diet']),json.dumps(data.get('allergens',json.loads(u['allergens']))),int(data.get('budget',u['budget'])),data.get('address',u['address']),data.get('lat',u['lat']),data.get('lng',u['lng']),u['id']))
                    u=c.execute('SELECT * FROM users WHERE id=?',(u['id'],)).fetchone()
                return self.sendj(profile(u))
            if path=='/api/chat': return self.sendj(answer(data.get('message',''),u))
            if path=='/api/tools':
                return self.sendj({'result':tool(data['name'],data.get('arguments',{}),u)})
            if path=='/mcp':
                method=data.get('method'); rid=data.get('id'); params=data.get('params',{})
                if method=='initialize': return self.sendj({'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':'2025-03-26','capabilities':{'tools':{}},'serverInfo':{'name':'twiggy-genie','version':'1.0.0'}}})
                if method=='notifications/initialized': return self.sendempty()
                if method=='tools/list': return self.sendj({'jsonrpc':'2.0','id':rid,'result':{'tools':[{'name':n,'description':d,'inputSchema':schema(s),'outputSchema':({'type':'array','items':{'type':'object','additionalProperties':True}} if n=='search_restaurants' else {'type':'object','additionalProperties':True})} for n,d,s in TOOLS]}})
                if method=='tools/call':
                    name=params.get('name'); args=params.get('arguments',{})
                    try: result=tool(name,args,u); return self.sendj({'jsonrpc':'2.0','id':rid,'result':{'content':[{'type':'text','text':json.dumps(result,ensure_ascii=False)}],'structuredContent':result,'isError':False}})
                    except Exception as e: return self.sendj({'jsonrpc':'2.0','id':rid,'result':{'content':[{'type':'text','text':str(e)}],'isError':True}})
                return self.sendj({'jsonrpc':'2.0','id':rid,'error':{'code':-32601,'message':'Method not found'}})
            return self.sendj({'error':'not found'},404)
        except Exception as e: return self.sendj({'error':str(e)},400)
    def log_message(self,*args): pass

if __name__=='__main__':
    init(); port=int(os.environ.get('PORT','8000')); print(f'Twiggy Genie listening on :{port}'); ThreadingHTTPServer(('0.0.0.0',port),Handler).serve_forever()
