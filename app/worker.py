import json, os, time
import psycopg2, redis

QUEUE, PROC = "queue:orders", "queue:processing"
r = redis.Redis(host=os.environ.get("REDIS_HOST", "redis"),
                password=os.environ["REDIS_PASSWORD"], decode_responses=True,
                socket_timeout=10, socket_connect_timeout=3)

def connect():
    while True:
        try:
            c = psycopg2.connect(host=os.environ.get("POSTGRES_HOST", "db"),
                                user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
                                dbname=os.environ["POSTGRES_DB"], connect_timeout=3)
            c.autocommit = True
            return c
        except Exception as e:
            print("pg indisponivel:", e, flush=True)
            time.sleep(2)

def heartbeat():
    open("/tmp/alive", "w").close()

def main():
    conn = connect()
    # se o worker morreu a meio, devolve à fila o que ficou "em processamento"
    while r.lmove(PROC, QUEUE, "LEFT", "RIGHT"):
        pass
    while True:
        heartbeat()
        try:
            raw = r.blmove(QUEUE, PROC, 5, "RIGHT", "LEFT")
        except redis.RedisError as e:
            print("redis erro:", e, flush=True)
            time.sleep(2)
            continue
        if raw is None:
            continue
        msg = json.loads(raw)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO orders (order_id, event_id, customer) VALUES (%s, %s, %s) "
                    "ON CONFLICT (order_id) DO NOTHING",
                    (msg["order_id"], msg["event_id"], msg["customer"]))
            r.lrem(PROC, 1, raw)
            r.delete(f"order:{msg['order_id']}")
            print(json.dumps({"event": "order_saved", "order_id": msg["order_id"]}), flush=True)
        except Exception as e:
            print("falha a gravar, volta para a fila:", e, flush=True)
            r.lrem(PROC, 1, raw)
            r.rpush(QUEUE, raw)
            try:
                conn.close()
            except Exception:
                pass
            conn = connect()

if __name__ == "__main__":
    main()