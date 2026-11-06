// Logged-in traffic: each VU logs in once as user<VU+1>, then loops
// GET person detail -> POST rating (-> POST comment every 3rd iteration) -> sleep.
// The sleep keeps every user under the app's own rate limits
// (ratings 25 / 5 min, comments 10 / 5 min), so we measure the write path,
// not the limiter.
import http from 'k6/http';
import { check, sleep } from 'k6';

const BASE = __ENV.BASE_URL || 'http://django:8000';
const VUS = parseInt(__ENV.VUS || '30', 10);
const DURATION = __ENV.DURATION || '60s';
const SLEEP = parseFloat(__ENV.SLEEP || '3');
const T = JSON.parse(open('/bench/out/targets.json'));
const skewed = (arr) => arr[Math.floor(arr.length * Math.pow(Math.random(), 3))];

export const options = {
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  thresholds: {
    'http_req_duration{name:login}': ['max>=0'],
    'http_req_duration{name:detail_auth}': ['max>=0'],
    'http_req_duration{name:rate}': ['max>=0'],
    'http_req_duration{name:comment}': ['max>=0'],
  },
  discardResponseBodies: true,
  noCookiesReset: true, // keep session + csrftoken across iterations
  scenarios: { main: { executor: 'constant-vus', vus: VUS, duration: DURATION } },
};

let loggedIn = false;
let iteration = 0;

function csrf() {
  const c = http.cookieJar().cookiesForURL(BASE).csrftoken;
  return c ? c[0] : '';
}

function login() {
  http.get(`${BASE}/login/`, { tags: { name: 'login_form' } });
  const res = http.post(
    `${BASE}/login/`,
    { username: `user${__VU + 1}`, password: T.password, csrfmiddlewaretoken: csrf() },
    { redirects: 0, tags: { name: 'login' } },
  );
  loggedIn = check(res, { 'login 302': (r) => r.status === 302 });
}

export default function () {
  if (!loggedIn) login();
  iteration += 1;
  const slug = skewed(T.slugs);

  const page = http.get(`${BASE}/person/${slug}/`, { tags: { name: 'detail_auth' } });
  check(page, { 'detail 200': (r) => r.status === 200 });

  const rate = http.post(
    `${BASE}/person/${slug}/rate/`,
    { score: String(1 + Math.floor(Math.random() * 10)), csrfmiddlewaretoken: csrf() },
    { redirects: 0, tags: { name: 'rate' } },
  );
  check(rate, { 'rate 302': (r) => r.status === 302 });

  if (iteration % 3 === 0) {
    const comment = http.post(
      `${BASE}/person/${slug}/comment/`,
      { content: `bench comment vu${__VU} it${iteration} ${Date.now()}`, csrfmiddlewaretoken: csrf() },
      { redirects: 0, tags: { name: 'comment' } },
    );
    check(comment, { 'comment 302': (r) => r.status === 302 });
  }
  sleep(SLEEP);
}

export function handleSummary(data) {
  const m = data.metrics;
  const fmt = (v) => (v === undefined ? '-' : v.toFixed(1));
  const names = ['login', 'detail_auth', 'rate', 'comment'];
  let out = `\n[write] vus=${VUS} reqs/s=${fmt(m.http_reqs.values.rate)} failed=${(m.http_req_failed.values.rate * 100).toFixed(2)}% checks=${(m.checks.values.rate * 100).toFixed(1)}%\n`;
  out += 'name          med     p95     p99     max (ms)\n';
  const latency = {};
  for (const n of names) {
    const v = m[`http_req_duration{name:${n}}`].values;
    latency[n] = v;
    out += `${n.padEnd(12)} ${fmt(v.med).padStart(6)} ${fmt(v['p(95)']).padStart(7)} ${fmt(v['p(99)']).padStart(7)} ${fmt(v.max).padStart(8)}\n`;
  }
  return {
    stdout: out,
    [`/bench/out/k6-${T.profile}-write.json`]: JSON.stringify(
      { vus: VUS, duration: DURATION, rps: m.http_reqs.values.rate, checks: m.checks.values.rate, latency },
      null,
      2,
    ),
  };
}
