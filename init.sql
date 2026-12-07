-- Second login used by the session-mode test.
CREATE ROLE pgdog_session LOGIN PASSWORD 'pgdog';
GRANT ALL ON SCHEMA public TO pgdog_session;
ALTER DEFAULT PRIVILEGES FOR ROLE pgdog IN SCHEMA public
    GRANT ALL ON TABLES TO pgdog_session;
