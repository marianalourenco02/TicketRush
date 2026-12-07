import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://localhost:8080';
http.setResponseCallback(http.expectedStatuses(200, 202, 409));

const stage = (rate, start, duration = '2m') => ({
    executor: 'constant-arrival-rate', rate, timeUnit: '1s',
    duration, preAllocatedVUs: 50, maxVUs: 400, startTime: start,
});

const smoke = __ENV.SMOKE === '1';

export const options = {
    scenarios: smoke
        ? { smoke: stage(20, '0s', '20s') }
        : { carga_1x: stage(20, '0s'), carga_5x: stage(100, '2m'), carga_10x: stage(200, '4m') },
    thresholds: {
        http_req_failed: ['rate<0.001'],
        'http_req_duration{name:reserve}': ['p(95)<150'],
    },
};

export default function () {
    if (Math.random() < 0.8) {
        const r = http.post(`${BASE}/tickets/reserve`,
            JSON.stringify({ event_id: 3, customer: 'k6' }),
            { headers: { 'Content-Type': 'application/json' }, tags: { name: 'reserve' } });
        check(r, { 'reserva aceite': (x) => x.status === 202 });
    } else {
        http.get(`${BASE}/events`, { tags: { name: 'events' } });
    }
}