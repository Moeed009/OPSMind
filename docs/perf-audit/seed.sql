-- Synthetic load-test data for the throwaway opsmind_load DB only.
\set ON_ERROR_STOP on
BEGIN;
-- main tenant + owner (fixed ids so k6 can use them)
INSERT INTO users (id,email,full_name) VALUES ('11111111-1111-4111-8111-111111111111','owner@loadco.test','Load Owner');
INSERT INTO tenants (id,name,slug,region) VALUES ('22222222-2222-4222-8222-222222222222','Load Co','load-co','us');
INSERT INTO memberships (tenant_id,user_id,role) VALUES ('22222222-2222-4222-8222-222222222222','11111111-1111-4111-8111-111111111111','owner');
-- 30 extra members
INSERT INTO users (id,email,full_name) SELECT gen_random_uuid(), 'member'||g||'@loadco.test','Member '||g FROM generate_series(1,30) g;
INSERT INTO memberships (tenant_id,user_id,role)
  SELECT '22222222-2222-4222-8222-222222222222', id, (ARRAY['admin','builder','reviewer','viewer'])[1+(row_number() over ())::int%4]
  FROM users WHERE email LIKE 'member%@loadco.test';
-- 39 other tenants, each with an owner
INSERT INTO users (id,email,full_name) SELECT gen_random_uuid(),'owner'||g||'@co'||g||'.test','Owner '||g FROM generate_series(1,39) g;
INSERT INTO tenants (id,name,slug,region,plan) SELECT gen_random_uuid(),'Company '||g,'company-'||g,(ARRAY['us','eu'])[1+g%2],(ARRAY['free','starter','pro'])[1+g%3] FROM generate_series(1,39) g;
INSERT INTO memberships (tenant_id,user_id,role)
  SELECT t.id,u.id,'owner' FROM tenants t JOIN users u ON u.email='owner'||substring(t.slug from 9)||'@co'||substring(t.slug from 9)||'.test' WHERE t.slug LIKE 'company-%';
-- departments: 8 in Load Co, 2 per other tenant
INSERT INTO departments (id,tenant_id,name,code,department_type)
  SELECT gen_random_uuid(),'22222222-2222-4222-8222-222222222222','Dept '||g,'d'||g,(ARRAY['support','finance','sales','legal','operations'])[1+g%5] FROM generate_series(1,8) g;
INSERT INTO departments (id,tenant_id,name,code,department_type)
  SELECT gen_random_uuid(),t.id,'Dept '||g,'d'||g,(ARRAY['support','finance'])[g] FROM tenants t, generate_series(1,2) g WHERE t.slug LIKE 'company-%';
INSERT INTO department_members (tenant_id,department_id,user_id)
  SELECT m.tenant_id, d.id, m.user_id FROM memberships m JOIN departments d ON d.tenant_id=m.tenant_id
  WHERE m.role<>'owner' AND m.tenant_id='22222222-2222-4222-8222-222222222222' AND (hashtext(m.user_id::text||d.id::text) % 3)=0;
-- workflows: 6 per department; one published version each
INSERT INTO workflows (id,tenant_id,department_id,name,created_by)
  SELECT gen_random_uuid(), d.tenant_id, d.id, d.name||' flow '||g, NULL FROM departments d, generate_series(1,6) g;
INSERT INTO workflow_versions (id,tenant_id,workflow_id,version_number,status)
  SELECT gen_random_uuid(), w.tenant_id, w.id, 1, 'published' FROM workflows w;
-- runs: 8000 in Load Co, 60 per other tenant, spread over 30 days
INSERT INTO runs (tenant_id,department_id,workflow_id,workflow_version_id,trigger_source,status,trace_id,created_at,started_at,finished_at,cost_usd,total_tokens)
  SELECT v.tenant_id, w.department_id, w.id, v.id, 'event',
         (ARRAY['succeeded','succeeded','succeeded','failed','waiting_human','running'])[1+(g%6)],
         md5(random()::text||g||v.id::text), now()-(random()*interval '30 days'), now()-interval '1 day', now()-interval '1 day', round((random()*0.02)::numeric,6), (random()*2000)::int
  FROM workflow_versions v JOIN workflows w ON w.id=v.workflow_id
  CROSS JOIN LATERAL generate_series(1, CASE WHEN v.tenant_id='22222222-2222-4222-8222-222222222222' THEN 167 ELSE 5 END) g;
-- notifications + audit logs + documents for Load Co
INSERT INTO notifications (tenant_id,user_id,type,title,is_read,created_at)
  SELECT '22222222-2222-4222-8222-222222222222','11111111-1111-4111-8111-111111111111','run_failed','Run failed '||g, g%4<>0, now()-(g||' minutes')::interval FROM generate_series(1,2000) g;
INSERT INTO audit_logs (tenant_id,actor_user_id,action,entity_type,created_at)
  SELECT '22222222-2222-4222-8222-222222222222','11111111-1111-4111-8111-111111111111','workflow.updated','workflow', now()-(g||' minutes')::interval FROM generate_series(1,6000) g;
INSERT INTO documents (tenant_id,department_id,source,title,status,scope)
  SELECT d.tenant_id, d.id, 'upload', 'Policy '||g||'.pdf', 'ready', 'department' FROM departments d, generate_series(1,40) g WHERE d.tenant_id='22222222-2222-4222-8222-222222222222';
COMMIT;
ANALYZE;
SELECT 'tenants',count(*) FROM tenants UNION ALL SELECT 'users',count(*) FROM users UNION ALL SELECT 'workflows',count(*) FROM workflows UNION ALL SELECT 'runs',count(*) FROM runs UNION ALL SELECT 'notifications',count(*) FROM notifications UNION ALL SELECT 'audit_logs',count(*) FROM audit_logs UNION ALL SELECT 'documents',count(*) FROM documents;
