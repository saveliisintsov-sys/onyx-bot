const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

// 1. Change openModalWindow to use innerHTML for desc
code = code.replace(/document\.getElementById\('modal-desc'\)\.innerText = desc;/, "document.getElementById('modal-desc').innerHTML = desc;");

// 2. Add fastSpinEnabled state
if (!code.includes("let fastSpinEnabled")) {
    code = code.replace(/let isSpinning = false;/, "let isSpinning = false;\nlet fastSpinEnabled = localStorage.getItem('onyx_fast_spin') === 'true';");
}

// 3. Rewrite openSettings
const newSettings = `function openSettings() {
    try {
        if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
            window.Telegram.WebApp.HapticFeedback.impactOccurred('light');
        }
    } catch (e) {}
    
    const fastSpin = localStorage.getItem('onyx_fast_spin') === 'true';
    
    const descHTML = \`
        <div style="text-align: left; margin-top: 15px;">
            <label style="display: flex; align-items: center; justify-content: space-between; padding: 10px; background: rgba(255,255,255,0.05); border-radius: 12px; border: 1px solid rgba(255,255,255,0.1);">
                <span style="font-size: 14px; font-weight: 600;">Быстрая рулетка (Без анимации)</span>
                <input type="checkbox" id="fast-spin-toggle" style="width: 20px; height: 20px; accent-color: #c084fc;" \${fastSpin ? 'checked' : ''} onchange="toggleFastSpin(this.checked)">
            </label>
        </div>
    \`;
    
    openModalWindow("НАСТРОЙКИ", descHTML, "ЗАКРЫТЬ", "close");
}

window.toggleFastSpin = function(checked) {
    localStorage.setItem('onyx_fast_spin', checked ? 'true' : 'false');
    fastSpinEnabled = checked;
};`;

code = code.replace(/function openSettings\(\) \{[\s\S]*?function openSupport\(\)/, newSettings + '\n\nfunction openSupport()');

fs.writeFileSync('main.js', code);
