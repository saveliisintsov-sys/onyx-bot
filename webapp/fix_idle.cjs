const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const newIdle = `function idleAnimation() {
    const time = performance.now() * 0.003;
    if (!isSpinning) {
        trackItems.forEach((item, i) => {
            const inner = item.querySelector('.roulette-item-inner');
            if (inner) {
                const levitation = Math.sin(time + i) * 6;
                inner.style.transform = \`translate3d(0, \${levitation}px, 0)\`;
            }
        });
    } else {
        // Just reset to 0 once if needed, but since it stops spinning it's fine
        // Actually to avoid thrashing, we don't touch transform during spin
    }
    
    animationFrameId = requestAnimationFrame(idleAnimation);
}`;

code = code.replace(/function idleAnimation\(\) \{[\s\S]*?requestAnimationFrame\(idleAnimation\);\s*\}/, newIdle);
fs.writeFileSync('main.js', code);
