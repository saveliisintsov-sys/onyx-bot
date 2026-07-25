const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const dailyRewardLogic = `

// ==========================================
// DAILY REWARD LOGIC
// ==========================================
function checkDailyReward() {
    const lastClaim = localStorage.getItem('onyx_last_daily_claim');
    const now = new Date().getTime();
    
    // 24 hours in milliseconds
    const dayInMs = 24 * 60 * 60 * 1000;
    
    if (!lastClaim || (now - parseInt(lastClaim)) >= dayInMs) {
        openModalWindow(
            "ЕЖЕДНЕВНЫЙ БОНУС", 
            "Вам доступен ежедневный подарок: 50 ⭐️!", 
            "Забрать", 
            "claim_daily_reward"
        );
    }
}

// Add handling in handleModalAction
`;

// we need to insert the daily reward function and also handle 'claim_daily_reward' in handleModalAction.

// 1. Add the function
code += dailyRewardLogic;

// 2. Add to handleModalAction
code = code.replace(/if \(modalActionType === "subscribe"\) \{/, `if (modalActionType === "claim_daily_reward") {
        currentStars += 50;
        localStorage.setItem('onyx_stars', currentStars);
        localStorage.setItem('onyx_last_daily_claim', new Date().getTime().toString());
        if (typeof updateStarsDisplay === 'function') updateStarsDisplay();
        closeModalWindow();
    } else if (modalActionType === "subscribe") {`);

// 3. Call checkDailyReward in hideSplashScreen or window onload
code = code.replace(/hideSplashScreen\(\) \{/, `hideSplashScreen() {
    setTimeout(checkDailyReward, 1000); // Check daily reward after splash`);

fs.writeFileSync('main.js', code);
