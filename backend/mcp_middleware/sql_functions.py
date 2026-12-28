"""Functions a query may call. Anything not listed is refused."""
from sqlglot import exp

ALLOWED = set('''
    and or not xor if case multiif coalesce ifnull nullif isnull isnotnull assumenotnull tonullable exists
    cast trycast tostring touint8 touint16 touint32 touint64 toint8 toint16 toint32 toint64
    tofloat32 tofloat64 todecimal32 todecimal64 tofloat64ornull tofloat32ornull toint32ornull tofloat64orzero toint32orzero
    round floor ceil ceiling trunc truncate abs sign sqrt pow power exp ln log log2 log10 mod modulo
    intdiv div safedivide greatest least plus minus multiply divide negate isnan isfinite
    concat concatws length charlength lengthutf8 empty notempty lower upper lowerutf8 upperutf8 trim ltrim rtrim
    substring substr substringutf8 left right leftutf8 rightutf8 replace replaceall replaceone replaceregexpall replaceregexpone
    position strposition stringposition locate positionutf8 positioncaseinsensitive positioncaseinsensitiveutf8
    startswith endswith like ilike notlike match regexplike extract split splitbychar splitbystring formatdatetime
    array arraycontains has hasany hasall arrayelement arrayjoin explode transform arraymap arrayfilter arraysum arrayavg
    arraymin arraymax arraycount arraysort arrayreversesort arrayreverse arraydistinct arrayuniq arrayconcat
    arrayslice arraystringconcat arraytostring arrayexists arrayall arraysize arrayenumerate indexof struct tuple tupleelement
    rownumber rank denserank percentrank cumedist ntile lag lead laginframe leadinframe firstvalue lastvalue nthvalue
    now today yesterday currentdate currenttimestamp todate todatetime toyear tomonth toquarter toisoweek toweek
    todayofmonth todayofweek tostartofmonth tostartofweek tostartofquarter tostartofyear datediff dateadd datesub
    adddays addmonths addweeks addyears year month day quarter week dayofweek dayofmonth date timestamptrunc datetrunc
    interval cityhash64 
'''.split())
# Aggregates are named separately: the parser accepts suffixes such as sumIf or avgOrNull.
AGGREGATES = tuple('''
    count sum avg min max any uniq quantile median stddev var corr covar grouparray groupuniqarray argmin argmax
    topk first last skew kurt entropy boundingratio approx percentile arrayagg ntile rank denserank rownumber
    cumedist percentrank nthvalue lag lead simplelinearregression groupbit studentt welch mannwhitney logicaland logicalor
'''.split())


def _names(node):
    named = isinstance(node, (exp.Anonymous, exp.AnonymousAggFunc, exp.ParameterizedAgg))
    found = [node.name] if named else [node.sql_name(), type(node).__name__]
    return {str(x).lower().replace('_', '') for x in found}


def refused_function(ast):
    """The first function that is not on the list, or None."""
    for node in ast.find_all(exp.Func):
        names = _names(node)
        if names & ALLOWED:
            continue
        if isinstance(node, exp.AggFunc) and any(n.startswith(AGGREGATES) for n in names):
            continue
        return sorted(names)[0]
    return None
