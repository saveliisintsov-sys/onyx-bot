const fs = require('fs');
let content = fs.readFileSync('main.js', 'utf8');

const targetStr = `spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 18px; height: 18px; vertical-align: middle; margin-left: 4px;">)';`;
const replacement = `spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 18px; height: 18px; vertical-align: middle; margin-left: 4px; margin-right: 4px;"> Stars)';`;

content = content.replace(targetStr, replacement);
fs.writeFileSync('main.js', content, 'utf8');
