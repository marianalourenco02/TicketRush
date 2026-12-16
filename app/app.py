import json, os, socket, time, uuid
from psycopg2 import pool
import redis
from flask import Flask, jsonify, request, g, Response
from prometheus_client import Counter, Histogram, CollectorRegistry, multiprocess, generate_latest, CONTENT_TYPE_LATEST

app = Flask(__name__)
HOST = socket.gethostname()     #identifica a réplica que respondeu
QUEUE = "queue:orders"
REQS = Counter("http_requests_total", "Pedidos HTTP", ["method", "endpoint", "status"])
LAT = Histogram("http_request_duration_seconds", "Latencia dos pedidos", ["endpoint"],
                buckets=(0.01, 0.025, 0.05, 0.1, 0.15, 0.25, 0.5, 1, 2.5))

r = redis.Redis(host=os.environ.get("REDIS_HOST", "redis"),
                password=os.environ["REDIS_PASSWORD"], decode_responses=True,
                socket_timeout=2, socket_connect_timeout=2)
_pool = None

def db():
    global _pool
    if _pool is None:
        _pool = pool.ThreadedConnectionPool(1,5,
            host=os.environ.get("POSTGRES_HOST", "db"),
            user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
            dbname=os.environ["POSTGRES_DB"], connect_timeout=3)
    return _pool

def query(sql, args=()):
    conn = db().getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(sql, args)
            rows = cur.fetchall()
        conn.rollback()
        return rows
    finally:
        db().putconn(conn)

# Reserva atómica: o Redis executa o script de forma indivisível,
# por isso o stock nunca fica negativo, mesmo com pedidos em simultâneo.
RESERVE = r.register_script("""
local s = redis.call('GET', KEYS[1])
if not s then return -1 end
if tonumber(s) <= 0 then return 0 end
redis.call('DECR', KEYS[1])
redis.call('LPUSH', KEYS[2], ARGV[1])
redis.call('SET', KEYS[3], 'pending', 'EX', 3600)
return 1
""")

def seed_stock():
    for _ in range(10):
        try:
            for eid, _name, cap in query("SELECT id, name, capacity FROM events"):
                r.setnx(f"stock:{eid}", cap)        # só cria se ainda não existir
            return
        except Exception:
            time.sleep(2)
            
seed_stock()

@app.get("/api/health")
def health():
    try:
        r.ping()
        return jsonify(status="ok", instance=HOST)
    except Exception as e:
        return jsonify(status="degraded", error=str(e)), 503

@app.get("/events")
def events():
    rows = query("SELECT id, name, capacity FROM events ORDER BY id")
    out = [{"id": i, "name": n, "capacity": c, "stock": int(r.get(f"stock:{i}") or 0)} for i, n, c in rows]
    return jsonify(instance=HOST, events=out)

@app.post("/tickets/reserve")
def reserve():
    body = request.get_json(silent=True) or {}
    try:
        event_id = int(body["event_id"])
        customer = str(body.get("customer", "anonimo"))[:100]
    except (KeyError, ValueError, TypeError):
        return jsonify(error="event_id obrigatorio"), 400
    order_id = str(uuid.uuid4())
    msg = json.dumps({"order_id": order_id, "event_id": event_id, "customer": customer})
    res = RESERVE(keys=[f"stock:{event_id}", QUEUE, f"order:{order_id}"], args=[msg])
    if res == -1:
        return jsonify(error="evento inexistente"), 404
    if res == 0:
        return jsonify(error="esgotado"), 409
    return jsonify(order_id=order_id, status="pending", instance=HOST), 202

@app.get("/orders/<order_id>")
def order(order_id):
    try:
        uuid.UUID(order_id)
    except ValueError:
        return jsonify(error="id invalido"), 400
    rows = query("SELECT event_id FROM orders WHERE order_id=%s", (order_id,))
    if rows:
        return jsonify(order_id=order_id, status="confirmed", event_id=rows[0][0])
    if r.exists(f"order:{order_id}"):
        return jsonify(order_id=order_id, status="pending")
    return jsonify(error="nao encontrada"), 404

@app.get("/api/stats")
def stats():
    return jsonify(queue=r.llen(QUEUE), processing=r.llen("queue:processing"))

@app.before_request
def start_timer():
    g.t0 = time.perf_counter()

@app.after_request
def record_metrics(resp):
    ep = request.url_rule.rule if request.url_rule else "unmatched"
    if ep not in ("/metrics", "/api/health"):
        REQS.labels(request.method, ep, str(resp.status_code)).inc()
        LAT.labels(ep).observe(time.perf_counter() - g.t0)
    return resp

@app.get("/metrics")
def metrics():
    registry = CollectorRegistry()
    multiprocess.MultiProcessCollector(registry)
    return Response(generate_latest(registry), mimetype=CONTENT_TYPE_LATEST)