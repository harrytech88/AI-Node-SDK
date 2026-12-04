-- Copyright (c) 2026 Dau Ngoc Hoang (Harry Dau)
-- SPDX-License-Identifier: MIT

SELECT 'CREATE DATABASE flowable'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'flowable')\gexec
