-- The official image runs this once, while initialising a new data volume.
-- Only the database container has access to the PostgreSQL admin account.
\getenv app_user APP_USER
\getenv app_password APP_PASSWORD
\getenv app_db POSTGRES_DB
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_password';
ALTER DATABASE :"app_db" OWNER TO :"app_user";
