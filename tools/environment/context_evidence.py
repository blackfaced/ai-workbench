"""Match expected project context in a native client's debug prompt-input messages."""
import json


def match_prompt_input(messages, *, project_instructions, rule_pin, team_guidance):
    """Return receipt checks for the developer and user inputs."""
    developer = json.dumps([m for m in messages if m.get('role') == 'developer'], ensure_ascii=False)
    user = json.dumps([m for m in messages if m.get('role') == 'user'], ensure_ascii=False)
    # Match embedded text with the same JSON escaping as the native messages.
    return {
        'project_instructions': json.dumps(project_instructions, ensure_ascii=False)[1:-1] in developer,
        'rule_pin': rule_pin in developer,
        'team_guidance': json.dumps(team_guidance, ensure_ascii=False)[1:-1] in user,
    }
