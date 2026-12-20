import http from 'k6/http';
import { Counter } from 'k6/metrics';

const r200 = new Counter('respostas_200');
const r429 = new Counter('respostas_429');

export const options = {
    scenarios: {
        abuso: {
            executor: 'constant-arrival-rate',
            rate: 600,
            timeUnit: '1s',
            duration: '10s',
            preAllocatedVUs: 200,
            maxVUs: 400,
        },
    },
};

export default function () {
    const res = http.get(__ENV.URL || 'http://host.docker.internal:8080/events');
    if (res.status === 200) r200.add(1);
    if (res.status === 429) r429.add(1);
}