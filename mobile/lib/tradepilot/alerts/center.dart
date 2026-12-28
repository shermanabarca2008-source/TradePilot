import 'package:flutter/material.dart';

import 'controller.dart';

class NoticeBell extends StatelessWidget {
  const NoticeBell({super.key, required this.controller});
  final NoticeController controller;
  @override
  Widget build(BuildContext context) => IconButton(
    tooltip: 'Notificaciones Paper',
    icon: const Icon(Icons.notifications_outlined),
    onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
      builder: (_) => NoticeCenter(controller: controller),
    )),
  );
}

class NoticeCenter extends StatelessWidget {
  const NoticeCenter({super.key, required this.controller});
  final NoticeController controller;

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
    animation: controller,
    builder: (context, _) {
      final c = controller;
      final p = c.preferences;
      final feed = c.feed;
      final colors = Theme.of(context).colorScheme;
      return Scaffold(
        appBar: AppBar(
          title: const Text('Notificaciones Paper'),
          actions: [
            IconButton(tooltip: 'Actualizar bandeja', onPressed: c.busy ? null : c.poll,
                icon: const Icon(Icons.refresh)),
          ],
        ),
        body: RefreshIndicator(
          onRefresh: c.poll,
          child: ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.fromLTRB(16, 6, 16, 28),
            children: [
              if (c.busy) const LinearProgressIndicator(),
              const Text('Avisos locales · solo con la app abierta y conectada por USB.',
                  style: TextStyle(color: Color(0xffa4b4c5))),
              const SizedBox(height: 14),
              Card(
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 8),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SwitchListTile(
                        title: const Text('Avisos del sistema Android'),
                        subtitle: const Text('No son autorización de compra ni venta.'),
                        value: p.enabled,
                        onChanged: c.busy || !c.ready ? null :
                            (v) => c.updatePreferences(p.copyWith(enabled: v)),
                      ),
                      SwitchListTile(
                        title: const Text('Propuestas pendientes'),
                        value: p.proposals,
                        onChanged: c.busy || !c.ready ? null :
                            (v) => c.updatePreferences(p.copyWith(proposals: v)),
                      ),
                      SwitchListTile(
                        title: const Text('Cambios de estado de órdenes'),
                        value: p.orders,
                        onChanged: c.busy || !c.ready ? null :
                            (v) => c.updatePreferences(p.copyWith(orders: v)),
                      ),
                      Padding(
                        padding: const EdgeInsets.fromLTRB(16, 6, 16, 12),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(c.android.allowed ? 'Permiso de Android habilitado'
                                : 'Permiso de Android no habilitado',
                                style: TextStyle(color: c.android.allowed ? const Color(0xff55d9bd) : colors.error)),
                            if (c.android.allowed && (!c.android.proposalAllowed || !c.android.orderAllowed))
                              const Text('Uno o más canales están desactivados en Ajustes de Android.'),
                            if (!c.android.allowed)
                              TextButton.icon(
                                onPressed: c.busy ? null : c.askPermission,
                                icon: const Icon(Icons.notifications_active_outlined),
                                label: const Text('Solicitar permiso'),
                              ),
                            const SizedBox(height: 6),
                            OutlinedButton.icon(
                              onPressed: c.busy || !p.enabled || !c.android.allowed ? null : c.demo,
                              icon: const Icon(Icons.notifications),
                              label: const Text('Probar notificación local'),
                            ),
                            if (c.message != null) Padding(
                              padding: const EdgeInsets.only(top: 8),
                              child: Text(c.message!),
                            ),
                            if (c.bridgeError != null) Padding(
                              padding: const EdgeInsets.only(top: 8),
                              child: Text(c.bridgeError!, style: TextStyle(color: colors.error)),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 18),
              Text('Bandeja de actividad', style: Theme.of(context).textTheme.headlineSmall),
              const SizedBox(height: 8),
              if (c.connectionError != null)
                Card(child: Padding(padding: const EdgeInsets.all(16),
                  child: Text(c.connectionError!, style: TextStyle(color: colors.error)))),
              if (feed == null && c.connectionError == null)
                const Padding(padding: EdgeInsets.all(12), child: Text('Esperando el informe local.')),
              if (feed != null) ...[
                Text('Últimos estados consultados: ${feed.items.length} · actualización cada 30 s.',
                    style: const TextStyle(color: Color(0xffa4b4c5))),
                if (!feed.bindingConsistent)
                  const Card(child: Padding(padding: EdgeInsets.all(14),
                      child: Text('Conflicto de cuenta: avisos automáticos bloqueados y órdenes ocultas.'))),
                if (feed.paused)
                  const Card(child: Padding(padding: EdgeInsets.all(14),
                      child: Text('Pausa manual: no se anuncian nuevas propuestas.'))),
                if (feed.items.isEmpty)
                  const Card(child: Padding(padding: EdgeInsets.all(16),
                      child: Text('Aún no hay propuestas ni órdenes registradas.'))),
                for (final item in feed.items)
                  Card(
                    child: ListTile(
                      leading: Icon(item.kind == 'proposal' ? Icons.inbox_outlined : Icons.receipt_long_outlined,
                          color: const Color(0xff55d9bd)),
                      title: Text(item.title),
                      subtitle: Text('${item.message}\n'
                          'Registro #${item.subjectId} · ${item.observedAt.toLocal().toString().substring(0, 16)}'),
                      isThreeLine: true,
                    ),
                  ),
                if (feed.hasMoreProposals || feed.hasMoreOrders)
                  const Text('Se muestran hasta 20 propuestas y 20 órdenes recientes.'),
              ],
              const SizedBox(height: 14),
              const Text('Los avisos no son push ni se garantizan en segundo plano. '
                  'La primera consulta establece una referencia sin anunciar registros anteriores.',
                  style: TextStyle(color: Color(0xffa4b4c5), fontSize: 12)),
            ],
          ),
        ),
      );
    },
  );
}
