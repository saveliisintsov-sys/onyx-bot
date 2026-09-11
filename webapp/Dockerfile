FROM nginx:alpine

# Собственная конфигурация фронтенд-nginx:
#  - root /usr/share/nginx/html (иначе nginx:alpine по умолчанию не отдаст файлы);
#  - try_files с фолбэком на index.html (SPA).
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Копируем статику в РАБОЧУЮ корневую папку nginx.
COPY index.html styles.css main.js /usr/share/nginx/html/
COPY onyx_mascot.png roulette.png /usr/share/nginx/html/
COPY public/ /usr/share/nginx/html/public/

# Публичные изображения доступны и в корне (для прямых <img src="*.png">).
COPY public/telegram_star.png /usr/share/nginx/html/
COPY public/inventory.png /usr/share/nginx/html/inventory.png
COPY public/candycane_nft.png public/diamond_ring_nft.png public/evil_eye_nft.png public/snake_box_nft.png public/snoop_cigar_nft.png public/tama_gadget_nft.png public/valentine_box_nft.png /usr/share/nginx/html/

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]