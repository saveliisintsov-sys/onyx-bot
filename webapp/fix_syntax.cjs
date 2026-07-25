const fs = require('fs');
let content = fs.readFileSync('main.js', 'utf8');

const targetStr = `    } else {
        spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 18px; height: 18px; vertical-align: middle;">)';
        spinTimer.style.display = 'block';
    }
} else {
        spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 16px; height: 16px; margin-left: 2px;">)';
        spinTimer.style.display = 'block';
    }
}`;

const replacement = `    } else {
        spinBtn.innerHTML = 'Spin (150 <img src="telegram_star.png" style="width: 18px; height: 18px; vertical-align: middle; margin-left: 4px;">)';
        spinTimer.style.display = 'block';
    }
}`;

content = content.replace(targetStr, replacement);
fs.writeFileSync('main.js', content, 'utf8');
