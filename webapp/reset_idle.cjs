const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

code = code.replace(/isSpinning = true;/g, `isSpinning = true;
    trackItems.forEach(item => {
        const inner = item.querySelector('.roulette-item-inner');
        if (inner) inner.style.transform = 'translate3d(0, 0px, 0)';
    });`);

fs.writeFileSync('main.js', code);
