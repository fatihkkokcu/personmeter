// Anonymous read traffic.
//   MODE=endpoint ENDPOINT=<name>  -> saturate one page with VUS virtual users (max throughput)
//   MODE=mix                       -> saturate with a weighted mix of all pages
//   MODE=rate RATE=<rps>           -> fixed arrival rate of the mix (latency at a realistic load)
import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://django:8000';
const MODE = __ENV.MODE || 'mix';
const ENDPOINT = __ENV.ENDPOINT || 'detail';
const VUS = parseInt(__ENV.VUS || '32', 10);
const DURATION = __ENV.DURATION || '30s';
const LABEL = __ENV.LABEL || `${MODE}${MODE === 'endpoint' ? '-' + ENDPOINT : ''}`;
const T = JSON.parse(open('/bench/out/targets.json'));

// Traffic follows popularity: slugs are ordered most-popular first.
const skewed = (arr) => arr[Math.floor(arr.length * Math.pow(Math.random(), 3))];
const any = (arr) => arr[Math.floor(Math.random() * arr.length)];
const peoplePages = Math.max(1, Math.ceil(T.slugs.length / 12));

const ENDPOINTS = {
  home: () => (Math.random() < 0.2 ? `/?category=${any(T.categories)}` : '/'),
  people: () => `/people/?page=${1 + Math.floor(peoplePages * Math.pow(Math.random(), 4))}`,
  detail: () => `/person/${skewed(T.slugs)}/`,
  search: () =>
    Math.random() < 0.3
      ? `/search/?q=&tags=${any(T.tags)}&min_rating=5&sort=-avg_rating`
      : `/search/?q=${any(T.search_terms)}`,
  toprated: () => '/top-rated/',
  collections: () => (Math.random() < 0.5 ? '/collections/' : `/collections/${any(T.collections)}/`),
};
const MIX = [
  ['detail', 50],
  ['home', 15],
  ['search', 15],
  ['people', 10],
  ['toprated', 5],
  ['collections', 5],
];
const MIX_TOTAL = MIX.reduce((s, [, w]) => s + w, 0);

function pickMix() {
  let r = Math.random() * MIX_TOTAL;
  for (const [name, w] of MIX) {
    if ((r -= w) < 0) return name;
  }
  return MIX[0][0];
}

const thresholds = {};
for (const [name] of MIX) thresholds[`http_req_duration{name:${name}}`] = ['max>=0'];

export const options = {
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  thresholds,
  discardResponseBodies: true,
  scenarios:
    MODE === 'rate'
      ? {
          main: {
            executor: 'constant-arrival-rate',
            rate: parseInt(__ENV.RATE || '30', 10),
            timeUnit: '1s',
            duration: DURATION,
            preAllocatedVUs: 50,
            maxVUs: 400,
          },
        }
      : { main: { executor: 'constant-vus', vus: VUS, duration: DURATION } },
};

export default function () {
  const name = MODE === 'endpoint' ? ENDPOINT : pickMix();
  const res = http.get(BASE + ENDPOINTS[name](), { tags: { name } });
  check(res, { 'status 200': (r) => r.status === 200 });
}

export function handleSummary(data) {
  const m = data.metrics;
  const fmt = (v) => (v === undefined ? '-' : v.toFixed(1));
  const rows = [['all', m.http_req_duration]];
  for (const [name] of MIX) {
    const sub = m[`http_req_duration{name:${name}}`];
    if (sub && sub.values.max > 0) rows.push([name, sub]);
  }
  let out = `\n[${LABEL}] reqs/s=${fmt(m.http_reqs.values.rate)} failed=${(m.http_req_failed.values.rate * 100).toFixed(2)}%\n`;
  out += 'name          med     p95     p99     max (ms)\n';
  for (const [name, metric] of rows) {
    const v = metric.values;
    out += `${name.padEnd(12)} ${fmt(v.med).padStart(6)} ${fmt(v['p(95)']).padStart(7)} ${fmt(v['p(99)']).padStart(7)} ${fmt(v.max).padStart(8)}\n`;
  }
  const result = {
    label: LABEL,
    mode: MODE,
    vus: VUS,
    duration: DURATION,
    rps: m.http_reqs.values.rate,
    failed_rate: m.http_req_failed.values.rate,
    latency: Object.fromEntries(rows.map(([n, metric]) => [n, metric.values])),
  };
  return {
    stdout: out,
    [`/bench/out/k6-${T.profile}-${LABEL}.json`]: JSON.stringify(result, null, 2),
  };
}
