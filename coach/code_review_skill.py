"""Load the versioned project review criteria for any configured model provider."""
import hashlib
from pathlib import Path

SKILL_PATH = Path(__file__).resolve().parents[1] / 'skills/agx-code-quality/SKILL.md'
SECTIONS = {
    'fps': ('Review scope', 'Shared checks', 'FPS checks', 'Report'),
    'racing': ('Review scope', 'Shared checks', 'Racing checks', 'Report'),
    'harness': ('Review scope', 'Shared checks', 'Harness checks', 'Report'),
}


def load(game):
    """Return routed criteria plus the identity of the complete skill file."""
    if game not in SECTIONS:
        raise ValueError('Unknown review scope: ' + str(game))
    try:
        raw = SKILL_PATH.read_bytes()
        source = raw.decode('utf-8')
        sections = {}
        for section in source.split('\n## ')[1:]:
            title, _, body = section.partition('\n')
            sections[title.strip()] = body.strip()
        missing = set(SECTIONS[game]) - sections.keys()
        if missing:
            raise ValueError('Missing skill sections: ' + ', '.join(sorted(missing)))
    except (OSError, UnicodeError, ValueError) as exc:
        return {'status': 'unavailable', 'path': str(SKILL_PATH), 'error': str(exc)[:300]}
    return {'status': 'loaded', 'name': 'agx-code-quality', 'path': str(SKILL_PATH),
            'sha256': hashlib.sha256(raw).hexdigest(),
            'instructions': '\n\n'.join('## ' + title + '\n' + sections[title] for title in SECTIONS[game])}


def identity(skill):
    return {key: value for key, value in skill.items() if key != 'instructions'}
