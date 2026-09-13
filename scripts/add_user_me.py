#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Add /api/user/me alias to get_user endpoint in main.py."""

p = r'C:\Users\savel\OneDrive\Desktop\onyx project\onyx-bot\main.py'
with open(p, 'r', encoding='utf-8') as f:
    c = f.read()

old = '@app.get("/api/user")\n@app.get("/user")  # Алиас без префикса'
new = '@app.get("/api/user")\n@app.get("/user/me")  # Алиас без префикса\n@app.get("/api/user/me")\n@app.get("/user")  # Алиас без префикса'

assert old in c, 'anchor not found'
c = c.replace(old, new, 1)

with open(p, 'w', encoding='utf-8', newline='\r\n') as f:
    f.write(c)

print('user/me alias added')