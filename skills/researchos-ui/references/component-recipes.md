# 组件配方

以下代码按仓库现有写法整理。复制后改文案和字段即可，不要换成另一套组件风格。

## Flutter：带三态的页面

```dart
class ExamplePage extends StatefulWidget {
  const ExamplePage({super.key});

  @override
  State<ExamplePage> createState() => _ExamplePageState();
}

class _ExamplePageState extends State<ExamplePage> {
  late Future<List<Item>> _future;

  @override
  void initState() {
    super.initState();
    _future = _load();
  }

  Future<List<Item>> _load() {
    final state = AppScope.of(context);
    final workspace = state.selectedWorkspace!;
    return state.api
        .get('/workspaces/${workspace.id}/items')
        .then((value) => jsonList(value).map(Item.fromJson).toList());
  }

  void _retry() => setState(() => _future = _load());

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<List<Item>>(
      future: _future,
      builder: (context, snapshot) {
        if (snapshot.connectionState != ConnectionState.done) {
          return const LoadingView();
        }
        if (snapshot.hasError) {
          return ErrorView(error: snapshot.error!, onRetry: _retry);
        }
        final items = snapshot.data ?? const [];
        if (items.isEmpty) {
          return const EmptyView(
            message: '还没有条目。创建第一个项目后会自动出现在这里。',
            icon: Icons.inbox_outlined,
          );
        }
        return ListView.separated(
          padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
          itemCount: items.length,
          separatorBuilder: (_, __) => const SizedBox(height: 10),
          itemBuilder: (context, index) => _ItemRow(item: items[index]),
        );
      },
    );
  }
}
```

## Flutter：Panel + 列表行

```dart
Panel(
  title: '进行中的实验',
  subtitle: '按最近更新时间排序',
  trailing: TextButton(
    onPressed: _openAll,
    child: const Text('查看全部'),
  ),
  child: Column(
    children: [
      for (final item in items)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.title,
                      style: Theme.of(context).textTheme.bodyMedium?.copyWith(
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      item.subtitle,
                      style: Theme.of(context).textTheme.bodySmall?.copyWith(
                        color: Theme.of(context).colorScheme.onSurfaceVariant,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              StatusBadge(label: item.statusLabel, tone: statusTone(item.status)),
            ],
          ),
        ),
    ],
  ),
)
```

## Flutter：空状态 + 主行动

```dart
Column(
  mainAxisSize: MainAxisSize.min,
  children: [
    Icon(Icons.science_outlined, size: 40, color: scheme.outline),
    const SizedBox(height: 10),
    Text(
      '这个项目还没有实验记录。',
      textAlign: TextAlign.center,
      style: theme.textTheme.bodyMedium?.copyWith(
        color: scheme.onSurfaceVariant,
      ),
    ),
    const SizedBox(height: 14),
    FilledButton.tonalIcon(
      onPressed: _create,
      icon: const Icon(Icons.add),
      label: const Text('登记实验'),
    ),
  ],
)
```

## Flutter：表单

```dart
Form(
  key: _formKey,
  child: Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      TextFormField(
        controller: _name,
        decoration: const InputDecoration(labelText: '名称'),
        validator: (value) =>
            (value == null || value.trim().isEmpty) ? '请填写名称' : null,
      ),
      const SizedBox(height: 12),
      TextFormField(
        controller: _note,
        decoration: const InputDecoration(labelText: '备注（可选）'),
        maxLines: 3,
      ),
      const SizedBox(height: 16),
      FilledButton(
        onPressed: _submitting ? null : _submit,
        child: _submitting
            ? const SizedBox(
                width: 18,
                height: 18,
                child: CircularProgressIndicator(strokeWidth: 2),
              )
            : const Text('保存'),
      ),
    ],
  ),
)
```

## Flutter：页面骨架

```dart
Scaffold(
  appBar: AppBar(title: const Text('实验')),
  body: ListView(
    padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
    children: const [
      PageHeader(title: '实验', subtitle: '记录参数、运行与结果'),
      SizedBox(height: 12),
      // panels...
    ],
  ),
)
```

## Web：Panel

```tsx
import styles from "./Example.module.css";

export function ExamplePanel({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="panel">
      <div className="row-between">
        <h2>{title}</h2>
      </div>
      {children}
    </section>
  );
}
```

## Web：提示条

```tsx
{error ? (
  <div className="notice error" role="alert">
    <strong>{error.code}</strong>
    <span>{error.message}</span>
    {error.requestId ? <span className="small mono">{error.requestId}</span> : null}
  </div>
) : null}
```

## Web：空状态

```tsx
{items.length === 0 ? (
  <div className="empty">
    <p>还没有条目。</p>
    <button className="primary" onClick={onCreate}>新建条目</button>
  </div>
) : null}
```

## Web：高密度表格

```tsx
<div className={styles.tableWrap}>
  <table className={styles.table}>
    <thead>
      <tr>
        <th>名称</th>
        <th className={styles.num}>引用数</th>
        <th>状态</th>
      </tr>
    </thead>
    <tbody>
      {rows.map((row) => (
        <tr key={row.id}>
          <td>{row.name}</td>
          <td className={styles.num}>{row.citations}</td>
          <td><span className={`badge ${row.tone}`}>{row.label}</span></td>
        </tr>
      ))}
    </tbody>
  </table>
</div>
```

```css
.tableWrap {
  overflow-x: auto;
  border: 1px solid var(--line);
  border-radius: 8px;
}

.table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}

.table th {
  position: sticky;
  top: 0;
  z-index: 1;
  background: var(--panel-raised);
  color: var(--muted);
  font-weight: 500;
  text-align: left;
  padding: 8px 10px;
  white-space: nowrap;
}

.table td {
  padding: 8px 10px;
  border-top: 1px solid var(--line);
}

.num {
  text-align: right;
  font-variant-numeric: tabular-nums;
}
```

## 状态映射

Flutter 用 `statusTone(status)`；Web 用徽标类名。新状态先补映射，再写界面，避免界面里堆 `switch`。

| 业务状态 | tone / class |
| --- | --- |
| completed / done / succeeded / active | success / `succeeded` |
| running / doing / in_progress | info / `running` |
| failed / blocked / overdue | danger / `failed` |
| paused / cancelled / archived / warning | warning / `cancelled` |
| queued / pending | neutral / `queued` |
