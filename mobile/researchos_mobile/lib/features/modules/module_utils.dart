import '../../core/api.dart';
import '../../core/models.dart';

/// Shared coercions for the full-replication module pages.
///
/// The web client reads many loosely typed payloads. These helpers keep the
/// Flutter pages honest: they only display values the server actually sent and
/// never substitute demo rows.
Map<String, dynamic> moduleMap(dynamic value) => jsonMap(value);

List<Map<String, dynamic>> moduleListOfMaps(dynamic value) => [
  for (final item in jsonList(value))
    if (item is Map) Map<String, dynamic>.from(item),
];

/// Reads list payloads that may be a bare list or `{items|results|data: [...]}`.
List<Map<String, dynamic>> moduleItems(dynamic payload, {String key = 'items'}) {
  if (payload is List) return moduleListOfMaps(payload);
  final map = moduleMap(payload);
  for (final candidate in [key, 'items', 'results', 'data', 'rows']) {
    final value = map[candidate];
    if (value is List) return moduleListOfMaps(value);
  }
  return const [];
}

String moduleText(dynamic value, [String fallback = '']) => textOf(value, fallback);

int moduleInt(dynamic value, [int fallback = 0]) => optionalInt(value) ?? fallback;

double moduleDouble(dynamic value, [double fallback = 0]) {
  if (value is num) return value.toDouble();
  return double.tryParse('${value ?? ''}') ?? fallback;
}

bool moduleBool(dynamic value, [bool fallback = false]) => boolOf(value, fallback);

DateTime? moduleDate(dynamic value) => dateOf(value);

/// Common page limits used by the backend; callers should still honour the
/// server's own clamp and display `total` when it is present.
const modulePageSize = 20;

/// Human-readable failure text. Never replaces a server error with a fake
/// success message.
String moduleFailureText(Object error) =>
    error is ApiException ? error.message : error.toString();

/// Extracts the `total` field when a paged endpoint returns one.
int? moduleTotal(dynamic payload) => optionalInt(moduleMap(payload)['total']);

/// Name of a record for list titles, without inventing content.
String moduleTitle(dynamic record, {String key = 'title'}) {
  final map = moduleMap(record);
  for (final candidate in [key, 'name', 'label', 'question', 'summary']) {
    final text = moduleText(map[candidate]);
    if (text.isNotEmpty) return text;
  }
  final id = moduleText(map['id']);
  return id.isEmpty ? '未命名记录' : id;
}
