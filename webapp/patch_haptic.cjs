const fs = require('fs');
let code = fs.readFileSync('main.js', 'utf8');

const hapticLogic = `
        const currentSectorIndexForHaptic = Math.floor((currentTrackPosition + ITEM_WIDTH / 2) / ITEM_WIDTH);
        if (typeof window.lastHapticSector === 'undefined') window.lastHapticSector = currentSectorIndexForHaptic;
        if (window.lastHapticSector !== currentSectorIndexForHaptic) {
            window.lastHapticSector = currentSectorIndexForHaptic;
            try {
                if (window.Telegram && window.Telegram.WebApp && window.Telegram.WebApp.HapticFeedback) {
                    window.Telegram.WebApp.HapticFeedback.selectionChanged();
                }
            } catch (e) {}
        }
`;

code = code.replace(/updateTrack\(currentTrackPosition\);/g, `updateTrack(currentTrackPosition);${hapticLogic}`);

fs.writeFileSync('main.js', code);
