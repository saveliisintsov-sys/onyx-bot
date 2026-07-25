const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

code = code.replace(/if \(isSpinning\) \{\s*item\.style\.filter = 'none';\s*item\.style\.opacity = '1';\s*return;\s*\}/g, `if (isSpinning) {
            if (item.style.filter !== 'none') item.style.filter = 'none';
            if (item.style.opacity !== '1') item.style.opacity = '1';
            return;
        }`);

fs.writeFileSync('main.js', code);
