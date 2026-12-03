SELECT 'CREATE DATABASE flowable'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'flowable')\gexec
