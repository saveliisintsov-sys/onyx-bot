const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const newUpdateTrack = `function updateTrack(positionX) {
    const track = document.getElementById('roulette-track');
    if (!track) return;
    
    // Pin to GPU with translate3d
    const translateX = 180 - positionX - (ITEM_WIDTH / 2);
    track.style.transform = \`translate3d(\${translateX}px, 0, 0)\`;

    // Avoid layout thrashing during high-speed spinning:
    // Only update opacities if we are near the end of the spin or idle,
    // otherwise the constant blur/opacity updates per frame kill the GPU.
    const isHighSpeed = isSpinning && (Math.abs(currentTrackPosition - positionX) > 20 || true); // just skip or do minimal

    trackItems.forEach((item, i) => {
        const distFromCenter = Math.abs(i * ITEM_WIDTH - positionX);
        
        if (distFromCenter > 450) {
            if (item.style.visibility !== 'hidden') item.style.visibility = 'hidden';
            return;
        } else {
            if (item.style.visibility === 'hidden') item.style.visibility = 'visible';
        }
        
        // Fast path for spinning to avoid blur recalculation thrashing
        if (isSpinning) {
            item.style.filter = 'none';
            item.style.opacity = '1';
            return;
        }
        
        if (distFromCenter > 75) {
            const blurVal = Math.min((distFromCenter - 75) * 0.08, 8);
            const opacityVal = Math.max(1 - (distFromCenter - 75) * 0.012, 0);
            item.style.filter = \`blur(\${blurVal}px)\`;
            item.style.opacity = opacityVal.toString();
        } else {
            item.style.filter = \`blur(0px)\`;
            item.style.opacity = '1';
        }
    });
}`;

code = code.replace(/function updateTrack\(positionX\) \{[\s\S]*?\}\s*function idleAnimation\(\) \{/, newUpdateTrack + '\n\nfunction idleAnimation() {');
fs.writeFileSync('main.js', code);
console.log("Patched updateTrack");
