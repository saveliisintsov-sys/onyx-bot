FROM nginx:alpine

# Copy only the static frontend files
COPY index.html styles.css main.js ./
COPY onyx_mascot.png roulette.png ./

# Copy public images to the root so they're accessible at /image.png
COPY public/ ./public/
COPY public/telegram_star.png ./
COPY public/Inventory.png ./inventory.png
COPY public/candycane_nft.png public/diamond_ring_nft.png public/evil_eye_nft.png public/snake_box_nft.png public/snoop_cigar_nft.png public/tama_gadget_nft.png public/valentine_box_nft.png ./

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]