BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM campus_app;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM campus_app;
ALTER DEFAULT PRIVILEGES FOR ROLE campus_owner IN SCHEMA public
  REVOKE ALL ON TABLES FROM campus_app;
ALTER DEFAULT PRIVILEGES FOR ROLE campus_owner IN SCHEMA public
  REVOKE ALL ON SEQUENCES FROM campus_app;
GRANT USAGE ON SCHEMA public TO campus_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON buildings, departments, rooms TO campus_app;
GRANT SELECT, INSERT, UPDATE (password_hash) ON users TO campus_app;
GRANT USAGE ON buildings_id_seq, departments_id_seq, rooms_id_seq, users_id_seq TO campus_app;
COMMIT;
