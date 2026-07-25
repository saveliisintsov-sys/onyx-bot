const fs = require('fs');
let css = fs.readFileSync('styles.css', 'utf-8');

// 1. Hardware acceleration: add translateZ(0) or will-change to animated things.
// 2. Reduce blur values
css = css.replace(/backdrop-filter: blur\((20px|40px|18px|15px)\)/g, 'backdrop-filter: blur(8px)');
css = css.replace(/-webkit-backdrop-filter: blur\((20px|40px|18px|15px)\)/g, '-webkit-backdrop-filter: blur(8px)');

css = css.replace(/backdrop-filter: blur\((18px|20px|40px|15px)\) (.*?);/g, 'backdrop-filter: blur(8px) $2;');
css = css.replace(/-webkit-backdrop-filter: blur\((18px|20px|40px|15px)\) (.*?);/g, '-webkit-backdrop-filter: blur(8px) $2;');

// 3. Remove heavy box-shadows
css = css.replace(/box-shadow: 0 25px 50px rgba\(0,0,0,0.8\)[^;]*;/g, 'box-shadow: 0 10px 20px rgba(0,0,0,0.5);');
css = css.replace(/box-shadow: 0 40px 80px rgba\(0,0,0,0.85\)[^;]*;/g, 'box-shadow: 0 15px 30px rgba(0,0,0,0.6);');

// 4. Add translateZ(0) to main interactive elements
css = css.replace(/\.nav-item \{/g, '.nav-item {\n    transform: translateZ(0);');
css = css.replace(/\.btn-donate \{/g, '.btn-donate {\n    transform: translateZ(0);');
css = css.replace(/\.btn-shop-buy \{/g, '.btn-shop-buy {\n    transform: translateZ(0);');
css = css.replace(/\.premium-card \{/g, '.premium-card {\n    transform: translateZ(0);');

fs.writeFileSync('styles.css', css);
console.log("Optimized styles.css");
