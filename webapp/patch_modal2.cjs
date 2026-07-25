const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

code = code.replace(/modalImage\.onerror = \(\) => \{ modalImage\.src = 'default-win\.png'; \};/, "modalImage.onerror = () => { modalImage.style.display = 'none'; };");

fs.writeFileSync('main.js', code);
