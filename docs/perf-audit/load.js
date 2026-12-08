import http from 'k6/http';
import { check, sleep } from 'k6';
const BASE = __ENV.BASE_URL || 'http://127.0.0.1:8001';
const T = open('./token.txt').trim();
const ST = open('./sa_token.txt').trim();
const D = __ENV.DEPT_ID, W = __ENV.WORKFLOW_ID;
const WS = { headers: { Authorization: 'Bearer ' + T, 'X-Tenant-ID': '22222222-2222-4222-8222-222222222222' } };
const SA = { headers: { Authorization: 'Bearer ' + ST } };
const ROUTES = [
  ['auth:/me', '/me', WS, 10], ['ws:/tenant', '/tenant', WS, 6],
  ['ws:/departments', '/departments', WS, 8], ['ws:/dept/dashboard', '/departments/' + D + '/dashboard', WS, 8],
  ['wf:/dept/workflows', '/departments/' + D + '/workflows', WS, 8], ['wf:/department-workflows', '/department-workflows', WS, 6],
  ['wf:/workflow/runs', '/departments/' + D + '/workflows/' + W + '/runs', WS, 5], ['ws:/runs', '/runs', WS, 6],
  ['ws:/notifications/unread', '/notifications/unread-count', WS, 10], ['ws:/notifications', '/notifications', WS, 4],
  ['kb:/knowledge', '/knowledge', WS, 5], ['ws:/members', '/members', WS, 3], ['ws:/audit-logs', '/audit-logs', WS, 2],
  ['sa:/overview', '/superadmin/overview', SA, 3], ['sa:/companies', '/superadmin/companies', SA, 3],
  ['sa:/ops/runs', '/superadmin/ops/runs', SA, 2], ['sa:/ai-usage', '/superadmin/ai-usage', SA, 1],
];
const TOTAL = ROUTES.reduce((a, r) => a + r[3], 0);
export const options = {
  stages: [ { duration: '20s', target: 20 }, { duration: '30s', target: 20 }, { duration: '30s', target: 100 }, { duration: '40s', target: 100 } ],
  summaryTrendStats: ['avg', 'p(50)', 'p(95)', 'p(99)', 'max'],
  thresholds: Object.fromEntries(ROUTES.map(r => ['http_req_duration{name:' + r[0] + '}', ['p(95)>=0']])),
};
export default function () {
  let x = Math.random() * TOTAL, r = ROUTES[0];
  for (const c of ROUTES) { x -= c[3]; if (x <= 0) { r = c; break; } }
  const res = http.get(BASE + r[1], Object.assign({ tags: { name: r[0] }, timeout: '30s' }, r[2]));
  check(res, { 'status 200': (s) => s.status === 200 });
  sleep(0.5 + Math.random());
}
