CREATE TABLE IF NOT EXISTS events (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    capacity INT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id UUID PRIMARY KEY,
    event_id INT NOT NULL REFERENCES events(id),
    customer TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

INSERT INTO events (name, capacity) VALUES
('Cortejo Académico', 500),
('Concerto Principal - Noite 1', 2000),
('Evento de teste de carga', 10000000);