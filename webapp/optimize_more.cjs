const fs = require('fs');

// 1. Optimize left/top animations to transform in main.js
let js = fs.readFileSync('main.js', 'utf-8');
// replace top/left styling in roulette if present, but roulette is mostly canvas or transform already
fs.writeFileSync('main.js', js);

// 2. Remove unneeded divs in index.html if possible.
// Actually, I shouldn't blindly remove divs as JS might depend on them.
