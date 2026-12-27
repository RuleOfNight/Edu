"""Keep large tool schemas local and resolve them on demand within one session."""
import json
import re


def tokens(value):
    return set(re.findall(r'[^\W_]+', value.casefold()))


def advertised(specs, budget):
    if len(json.dumps(specs, ensure_ascii=False)) <= budget:
        return list(specs.values()), False
    lookup = dict(name='inspect_tools', description='Find permitted tools by topic or exact name. Empty search lists them. Use offset for the next page.', inputSchema={
        'type': 'object', 'properties': {'query': {'type': 'string'}, 'offset': {'type':'integer', 'minimum':0}},
        'additionalProperties': False,
    })
    execute = dict(name='run_tool', description='Invoke a discovered tool by name with arguments matching its schema.', inputSchema={
        'type': 'object', 'required': ['name','arguments'], 'additionalProperties':False,
        'properties': {'name':{'type':'string'}, 'arguments':{'type':'object'}},
    })
    return [lookup, execute], True


def search(specs, args, budget):
    query = args.get('query', '')
    offset = args.get('offset', 0)
    words = tokens(query)
    def score(spec):
        return (spec['name'] == query, len(words & tokens(spec['name'] + ' ' + spec['description'])))
    ranked = sorted(specs.values(), key=score, reverse=True)
    found = []
    for spec in ranked[offset:]:
        size = len(json.dumps(spec, ensure_ascii=False))
        if found and size > budget:
            break
        found.append(spec)
        budget -= size
        if spec['name'] == query:
            break
    data = {'matches':found}
    if offset + len(found) < len(ranked):
        data['next_offset'] = offset + len(found)
    return data
