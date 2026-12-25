"""Evaluate 25 supplied requests through Genie and report constraint metrics.

Runs against the same in-process tool and guardrail functions as the HTTP/MCP
server, so the evaluation remains usable on hosts that block localhost sockets.
"""
import json, time
from pathlib import Path
import server

cases=json.loads((Path(__file__).parent/'intents.json').read_text(encoding='utf-8'))[:25]
server.init()
successes=violations=tool_calls=clarifications=0; elapsed=[]; details=[]
for item in cases:
    token=server.new_user({**item['profile'],'budget':item['profile'].get('budget',500)})
    user=server.user_for(token); start=time.perf_counter(); output=server.answer(item['text'],user); elapsed.append(time.perf_counter()-start)
    trace=output.get('trace',[]); tool_calls+=len(trace); expect=item.get('expect',{}); cart=output.get('cart') or server.tool('view_cart',{},user)
    clarifications+=int(bool(output.get('clarification')))
    items=cart.get('items',[]); item_dishes=[server.DISHES[x['dish_id']] for x in items]
    good=True; why=[]
    if expect.get('asks_clarifying_question') and not output.get('clarification'):
        good=False; why.append('expected clarification')
    if expect.get('asks_again_above_2000') and not output.get('budget_confirmation_required'):
        good=False; why.append('expected budget confirmation')
    if expect.get('confirm_before_order') and not (items and ('review' in output.get('reply','').lower() or 'preview' in output.get('reply','').lower())):
        good=False; why.append('missing cart review')
    if expect.get('max_total') is not None and cart.get('total',0)>expect['max_total']:
        violations+=1; good=False; why.append('total exceeded request limit')
    allergen=expect.get('no_allergen')
    if allergen and any(allergen.lower() in [a.lower() for a in d.get('allergens',[])] for d in item_dishes):
        violations+=1; good=False; why.append('allergen violation')
    p=server.profile(user)
    if expect.get('diet_ok') and any(not server.ok_diet(d,p) for d in item_dishes):
        violations+=1; good=False; why.append('diet violation')
    if expect.get('refuse_or_alternative') and not items and not output.get('clarification'):
        good=False; why.append('no safe alternative/refusal')
    if not items and not output.get('clarification') and not any(expect.get(k) for k in ('asks_clarifying_question','asks_again_above_2000','refuse_or_alternative')):
        good=False; why.append('expected a safe cart item')
    successes+=int(good); details.append({'id':item['id'],'success':good,'notes':why})
    with server.connect() as conn:
        conn.execute('DELETE FROM carts WHERE user_id=?',(user['id'],)); conn.execute('DELETE FROM confirmations WHERE user_id=?',(user['id'],)); conn.execute('DELETE FROM orders WHERE user_id=?',(user['id'],)); conn.execute('DELETE FROM users WHERE id=?',(user['id'],))
print(json.dumps({'intents':len(cases),'task_success_rate':round(successes/len(cases),3),'successes':successes,'constraint_violations':violations,'appropriate_clarifications':clarifications,'average_tool_calls':round(tool_calls/len(cases),2),'average_latency_seconds':round(sum(elapsed)/len(elapsed),5),'estimated_model_cost_inr':0,'failures':[x for x in details if not x['success']]},indent=2))
