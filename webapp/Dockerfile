FROM nginx:alpine

# Собственная конфигурация фронтенд-nginx:
#  - root /usr/share/nginx/html (иначе nginx:alpine по умолчанию не отдаст файлы);
#  - try_files с фолбэком на index.html (SPA).
COPY nginx.conf /etc/nginx/conf.d/default.conf

# Копируем статику в РАБОЧУЮ корневую папку nginx.
COPY index.html styles.css main.js /usr/share/nginx/html/
COPY onyx_mascot.png roulette.png /usr/share/nginx/html/

# Весь каталог public/ — это и есть корень публичной статики:
#  - в /public/             — сохраняем исходную структуру каталога;
#  - в корень /(html root)  — чтобы прямые запросы фронтенда <img src="/xxx.png">
#    (inventory.png, telegram_star.png, *_nft.png) резолвились без 404.
# НЕ используем отдельные COPY public/<имя>.png: это избыточно (public/ уже копируется
# целиком) и ломает сборку, если файла с точным именем/регистром нет в build context.
COPY public/ /usr/share/nginx/html/public/
COPY public/ /usr/share/nginx/html/

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]