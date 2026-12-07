import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_markdown_plus/flutter_markdown_plus.dart';

import 'widgets.dart';

/// One tab inside a [ModuleGroupScaffold].
class ModuleTab {
  const ModuleTab({required this.label, required this.child});

  final String label;
  final Widget child;
}

/// Scaffold shared by every full-replication module group.
///
/// It keeps the navigation and loading/empty/error language consistent while
/// each group owns its own API calls and forms.
class ModuleGroupScaffold extends StatelessWidget {
  const ModuleGroupScaffold({
    super.key,
    required this.title,
    this.subtitle,
    this.actions = const [],
    required this.tabs,
  });

  final String title;
  final String? subtitle;
  final List<Widget> actions;
  final List<ModuleTab> tabs;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final single = tabs.length == 1;
    final body = single
        ? tabs.first.child
        : TabBarView(children: [for (final tab in tabs) tab.child]);
    return DefaultTabController(
      length: tabs.length,
      child: Scaffold(
        appBar: AppBar(
          title: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, maxLines: 1, overflow: TextOverflow.ellipsis),
              if (subtitle != null)
                Text(
                  subtitle!,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onSurfaceVariant,
                    fontWeight: FontWeight.w400,
                  ),
                ),
            ],
          ),
          actions: actions,
          bottom: single
              ? null
              : TabBar(
                  isScrollable: true,
                  tabAlignment: TabAlignment.start,
                  tabs: [for (final tab in tabs) Tab(text: tab.label)],
                ),
        ),
        body: body,
      ),
    );
  }
}

/// A panel that explains a missing permission or an unavailable capability.
class ModuleNotice extends StatelessWidget {
  const ModuleNotice({super.key, required this.message, this.icon = Icons.info_outline});

  final String message;
  final IconData icon;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.secondaryContainer,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Row(
        children: [
          Icon(icon, size: 18, color: theme.colorScheme.onSecondaryContainer),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              message,
              style: theme.textTheme.bodySmall?.copyWith(
                color: theme.colorScheme.onSecondaryContainer,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Read-only key/value block for arbitrary backend metadata.
class ModuleFacts extends StatelessWidget {
  const ModuleFacts({super.key, required this.values, this.columns = 2});

  final Map<String, dynamic> values;
  final int columns;

  @override
  Widget build(BuildContext context) {
    final entries = values.entries
        .where((entry) => entry.value != null && '${entry.value}'.trim().isNotEmpty)
        .toList();
    if (entries.isEmpty) return const SizedBox.shrink();
    final theme = Theme.of(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = columns <= 1 ? constraints.maxWidth : (constraints.maxWidth - 8) / 2;
        return Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final entry in entries)
              SizedBox(
                width: width,
                child: Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: theme.colorScheme.surfaceContainerLow,
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        entry.key,
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: theme.colorScheme.onSurfaceVariant,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text('${entry.value}', style: theme.textTheme.bodyMedium),
                    ],
                  ),
                ),
              ),
          ],
        );
      },
    );
  }
}

/// Renders a backend map/list when the schema is intentionally open-ended.
class ModuleJsonView extends StatelessWidget {
  const ModuleJsonView({super.key, required this.data, this.maxHeight = 360});

  final dynamic data;
  final double maxHeight;

  @override
  Widget build(BuildContext context) {
    final text = const JsonEncoder.withIndent('  ').convert(data);
    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: maxHeight),
      child: Container(
        width: double.infinity,
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: Theme.of(context).colorScheme.surfaceContainerLow,
          borderRadius: BorderRadius.circular(10),
        ),
        child: SingleChildScrollView(
          child: SelectableText(
            text,
            style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
          ),
        ),
      ),
    );
  }
}

/// Markdown view backed by the maintained flutter_markdown_plus package.
class ModuleMarkdown extends StatelessWidget {
  const ModuleMarkdown({super.key, required this.data});

  final String data;

  @override
  Widget build(BuildContext context) => MarkdownBody(
    data: data,
    selectable: true,
    styleSheet: MarkdownStyleSheet.fromTheme(Theme.of(context)),
  );
}

/// Lightweight bar chart that avoids coupling every module to a chart API.
class ModuleBarChart extends StatelessWidget {
  const ModuleBarChart({
    super.key,
    required this.values,
    this.height = 180,
    this.unit = '',
  });

  final Map<String, double> values;
  final double height;
  final String unit;

  @override
  Widget build(BuildContext context) {
    if (values.isEmpty) {
      return const EmptyView(message: '暂无可绘制的指标', icon: Icons.bar_chart_outlined);
    }
    final theme = Theme.of(context);
    final maxValue = values.values.fold<double>(0, (max, value) => value > max ? value : max);
    return SizedBox(
      height: height,
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          for (final entry in values.entries)
            Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.end,
                  children: [
                    Text(
                      '${_format(entry.value)}$unit',
                      style: theme.textTheme.bodySmall,
                      textAlign: TextAlign.center,
                    ),
                    const SizedBox(height: 4),
                    Flexible(
                      child: Container(
                        width: double.infinity,
                        height: maxValue <= 0
                            ? 2
                            : (height - 44) * (entry.value.abs() / maxValue),
                        decoration: BoxDecoration(
                          color: theme.colorScheme.primary,
                          borderRadius: const BorderRadius.vertical(top: Radius.circular(6)),
                        ),
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      entry.key,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                      style: theme.textTheme.bodySmall?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }

  static String _format(double value) =>
      value == value.roundToDouble() ? value.toStringAsFixed(0) : value.toStringAsFixed(2);
}

/// Lists arbitrary backend rows without inventing fields.
class ModuleRecords extends StatelessWidget {
  const ModuleRecords({
    super.key,
    required this.records,
    this.titleKey = 'title',
    this.subtitleKeys = const [],
    this.emptyMessage = '暂无记录',
    this.onTap,
  });

  final List<Map<String, dynamic>> records;
  final String titleKey;
  final List<String> subtitleKeys;
  final String emptyMessage;
  final void Function(Map<String, dynamic> record)? onTap;

  @override
  Widget build(BuildContext context) {
    if (records.isEmpty) {
      return EmptyView(message: emptyMessage);
    }
    return Column(
      children: [
        for (final record in records)
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(_text(record[titleKey], '未命名记录')),
            subtitle: subtitleKeys.isEmpty
                ? null
                : Text(
                    subtitleKeys
                        .map((key) => _text(record[key], ''))
                        .where((value) => value.isNotEmpty)
                        .join(' · '),
                  ),
            trailing: onTap == null ? null : const Icon(Icons.chevron_right),
            onTap: onTap == null ? null : () => onTap!(record),
          ),
      ],
    );
  }

  static String _text(dynamic value, String fallback) {
    final text = value?.toString().trim() ?? '';
    return text.isEmpty ? fallback : text;
  }
}
