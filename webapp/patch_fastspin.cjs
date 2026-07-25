const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const replacement = `
    if (fastSpinEnabled) {
        const baseRepetition = 5;
        if (typeof currentTrackPosition !== 'undefined') {
            currentTrackPosition = (baseRepetition * numSectors + targetSectorIndex) * ITEM_WIDTH;
        }
        if (typeof isSpinning !== 'undefined') { isSpinning = false; }
        if (typeof updateTrack === 'function') { updateTrack(currentTrackPosition); }
        
        if (typeof processWin === 'function') {
            processWin(currentSectors[targetSectorIndex]);
        } else {
            // fallback if it's the other context
            processWin(currentSectors[targetSectorIndex]);
        }
    } else {
        requestAnimationFrame(animateWheel);
    }
`;

code = code.replace(/\s*\}\s*requestAnimationFrame\(animateWheel\);\s*\}/g, `
    }
    ${replacement}
}`);

fs.writeFileSync('main.js', code);
