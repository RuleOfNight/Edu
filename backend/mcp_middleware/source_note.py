"""Find out what a query really read: which terms, schools, classes, subjects and students.

The note comes from the data, with the same tables and conditions as the query. The model
has no part in it, so it still holds when the answer describes its own scope wrongly.
"""
from __future__ import annotations

from sqlglot import exp

from .join_checks import use_real_columns, visible_ctes
from .pruning import sources_of
from .registry import VIRTUAL_TABLES

MOST = 4
SHOWN = 4
# Key in the note: column with the words to show, column to count.
LISTS = {
    'schools': ('school_name', 'school_id'), 'years': ('school_year_label', 'school_year_id'),
    'terms': ('term_id', 'term_id'), 'classes': ('classroom_name', 'classroom_id'),
    'subjects': ('subject_name', 'subject_id'),
}


def _table_of(source):
    if isinstance(source, exp.Table) and source.db == 'ai_mcp':
        return next((t for t in VIRTUAL_TABLES.values() if t.get('view_short') == source.this.name), None)
    return None


def _probe(select, alias, table):
    query = exp.Select()
    for key in ('from_', 'from', 'joins', 'where', 'prewhere'):
        value = select.args.get(key)
        if value:
            query.set(key, [x.copy() for x in value] if isinstance(value, list) else value.copy())
    use_real_columns(query, select, ('where', 'prewhere'))
    name = exp.to_identifier(alias).sql(dialect='clickhouse')
    fields = ['count() AS row_total']
    for key, (words, code) in LISTS.items():
        if {words, code} <= set(table['columns']):
            fields += [f'groupUniqArray({SHOWN})({name}.{words}) AS {key}', f'uniqExact({name}.{code}) AS {key}_total']
    if 'student_id' in table['columns']:
        fields.append(f'uniqExact({name}.student_id) AS students_total')
    body = query.sql(dialect='clickhouse').removeprefix('SELECT').strip()
    ctes = [c.sql(dialect='clickhouse') for c in visible_ctes(select)]
    return ('WITH ' + ', '.join(ctes) + ' ' if ctes else '') + f"SELECT {', '.join(fields)} {body}"


def source_probes(ast):
    """(table title, query) for each table read, in the order the query names them."""
    found = []
    for select in ast.find_all(exp.Select):
        for alias, source in sources_of(select).items():
            table = _table_of(source)
            if table is None:
                continue
            item = (table.get('title') or table.get('summary') or table['name'], _probe(select, alias, table))
            if item not in found:
                found.append(item)
    return found[:MOST]


def read_sources(probes, run):
    """A probe that fails leaves its title only. The answer itself must not depend on it."""
    notes = []
    for title, sql in probes:
        note = {'title': title}
        try:
            row = run(sql)['rows'][0]
        except Exception:
            row = {}
        for key, value in row.items():
            note[key] = sorted(value) if isinstance(value, list) else value
        if note not in notes:
            notes.append(note)
    return notes
