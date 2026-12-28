import 'package:flutter/material.dart';

import '../alerts/center.dart';
import '../alerts/controller.dart';
import 'api.dart';
import 'models.dart';

class SettingsAction extends StatelessWidget {
  const SettingsAction({super.key, required this.notices});
  final NoticeController notices;

  @override
  Widget build(BuildContext context) => IconButton(
    tooltip: 'Configuración Paper',
    icon: const Icon(Icons.settings_outlined),
    onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
      builder: (_) => SettingsScreen(client: LocalControlApi(), notices: notices),
    )),
  );
}

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key, required this.client, this.notices});
  final ControlClient client;
  final NoticeController? notices;

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  final _tokenField = TextEditingController();
  String? _token; // Session only, never persisted.
  SettingsSnapshot? _snapshot;
  String _mode = 'manual_confirmation';
  int _capital = 300;
  int _window = 60;
  bool _busy = false;
  bool _stale = false;
  String? _message;
  String? _error;

  @override
  void dispose() {
    _token = null;
    _tokenField.clear();
    _tokenField.dispose();
    super.dispose();
  }

  void _accept(SettingsSnapshot snapshot, String? message) {
    _snapshot = snapshot;
    _mode = snapshot.plannedMode;
    _capital = snapshot.plannedCapital;
    _window = snapshot.plannedWindow;
    _stale = false;
    _message = message;
    _error = null;
  }

  Future<void> _run(Future<SettingsSnapshot> Function(String) operation,
      {String? text, bool login = false}) async {
    if (_busy || !mounted) return;
    final token = login ? _tokenField.text.trim() : _token;
    if (token == null || !LocalControlApi.tokenPattern.hasMatch(token)) {
      setState(() => _error = 'Introduce el token privado de 64 caracteres.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
      _message = null;
    });
    try {
      final result = await operation(token);
      if (!mounted) return;
      setState(() {
        _token = token;
        _tokenField.clear();
        _accept(result,text);
      });
    } catch (error) {
      if (!mounted) return;
      setState(() {
        _error = error is ControlFailure ? error.message : 'No se confirmó el estado local.';
        if (error is ControlFailure && error.status == 401) {
          _token = null;
          _tokenField.clear();
          _snapshot = null;
        }
        _stale = true;
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _login() => _run(widget.client.read,login:true);

  Future<void> _reload() => _run(widget.client.read);

  void _disconnect() {
    if (_busy) return;
    setState(() {
      _token = null;
      _snapshot = null;
      _tokenField.clear();
      _message = null;
      _error = null;
      _stale = false;
    });
  }

  Future<void> _save(SettingsSnapshot snapshot) => _run(
      (token) => widget.client.preferences(token,snapshot.preferencesBody(
        mode:_mode,capital:_capital,window:_window)),
      text:'Preferencias guardadas. No cambian los límites ni autorizan operaciones.');

  Future<void> _pauseNow() => _run(widget.client.pause,
      text:'Pausa persistente registrada. No cancela una orden ya enviada.');

  Future<void> _resume(SettingsSnapshot snapshot) async {
    final confirm = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Reanudar análisis Paper'),
        content: Text('Retirarás la pausa persistente. Esto no habilita órdenes automáticas, '
            'no elimina controles de riesgo ni confirma una operación.'
            '${snapshot.environmentPaused ? '\n\nLa pausa de entorno seguirá activa.' : ''}'),
        actions: [
          TextButton(onPressed:()=>Navigator.pop(context,false),child:const Text('Cancelar')),
          FilledButton(onPressed:()=>Navigator.pop(context,true),child:const Text('Reanudar análisis')),
        ],
      ),
    );
    if (confirm != true || !mounted || _stale) return;
    await _run((token)=>widget.client.resume(token,snapshot),
      text:'Pausa persistente retirada. Comprueba la pausa efectiva.');
  }

  @override
  Widget build(BuildContext context) {
    final s=_snapshot;
    final colors=Theme.of(context).colorScheme;
    final canChange=s!=null && !_busy && !_stale;
    final dirty=s!=null && (_mode!=s.plannedMode || _capital!=s.plannedCapital || _window!=s.plannedWindow);
    return Scaffold(
      appBar: AppBar(
        title: const Text('Configuración Paper'),
        actions: [
          if (_token != null) IconButton(tooltip:'Actualizar configuración',
              onPressed:_busy?null:_reload,icon:const Icon(Icons.refresh)),
          if (_token != null) IconButton(tooltip:'Cerrar sesión de control',
              onPressed:_busy?null:_disconnect,icon:const Icon(Icons.lock_outline)),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(16,8,16,28),
        children: [
          if (_busy) const LinearProgressIndicator(),
          if (_error != null) Card(child:Padding(padding:const EdgeInsets.all(16),
            child:Text(_error!,style:TextStyle(color:colors.error)))),
          if (_message != null) Card(child:Padding(padding:const EdgeInsets.all(16),child:Text(_message!))),
          if (_token == null) ...[
            const Text('Acceso de control local'),
            const SizedBox(height:10),
            const Text('Introduce el token generado en tu computadora. Solo se conserva en memoria '
                'durante esta pantalla. No es una clave Alpaca.'),
            const SizedBox(height:14),
            TextField(
              controller:_tokenField,
              enabled:!_busy,
              obscureText:true,
              enableSuggestions:false,
              autocorrect:false,
              decoration:const InputDecoration(labelText:'Token local',border:OutlineInputBorder()),
              onSubmitted:(_)=>_login(),
            ),
            const SizedBox(height:10),
            FilledButton.icon(onPressed:_busy?null:_login,icon:const Icon(Icons.lock_open),
                label:const Text('Conectar configuración')),
          ] else if (s != null) ...[
            if (_stale)
              const Card(child:Padding(padding:EdgeInsets.all(16),
                child:Text('Estado no confirmado. Actualiza antes de cambiar preferencias o reanudar.'))),
            Text('Pausa efectiva',style:Theme.of(context).textTheme.headlineSmall),
            Card(
              child:Padding(padding:const EdgeInsets.all(16),child:Column(
                crossAxisAlignment:CrossAxisAlignment.start,
                children:[
                  Row(children:[
                    Icon(s.effectivePaused?Icons.pause_circle:Icons.shield_outlined,
                        color:s.effectivePaused?colors.error:const Color(0xff55d9bd)),
                    const SizedBox(width:8),
                    Expanded(child:Text(s.effectivePaused?'PAUSADO':'Sin pausa efectiva',
                        style:Theme.of(context).textTheme.titleLarge)),
                  ]),
                  const SizedBox(height:10),
                  Text('Pausa guardada: ${s.persistentPaused?'activa':'inactiva'}'),
                  Text('Pausa de entorno: ${s.environmentPaused?'activa':'inactiva'}'),
                  const SizedBox(height:8),
                  const Text('Bloquea nuevas evaluaciones, propuestas y envíos controlados. '
                      'No cancela una orden ya enviada.'),
                  const SizedBox(height:12),
                  FilledButton.icon(
                    onPressed:_busy?null:_pauseNow,
                    icon:const Icon(Icons.pause),
                    label:const Text('Activar pausa'),
                    style:FilledButton.styleFrom(backgroundColor:colors.error,foregroundColor:colors.onError),
                  ),
                  if(s.persistentPaused) OutlinedButton.icon(
                    onPressed:canChange?()=>_resume(s):null,
                    icon:const Icon(Icons.play_arrow),
                    label:const Text('Reanudar análisis'),
                  ),
                ],
              )),
            ),
            const SizedBox(height:18),
            Text('Preferencias planificadas',style:Theme.of(context).textTheme.headlineSmall),
            const SizedBox(height:6),
            const Text('Guardadas para fases futuras. Aún no controlan la estrategia ni las órdenes.'),
            Card(
              child:Padding(padding:const EdgeInsets.all(16),child:Column(
                crossAxisAlignment:CrossAxisAlignment.start,
                children:[
                  const Text('Modalidad futura'),
                  DropdownButton<String>(
                    value:_mode,
                    isExpanded:true,
                    items:plannedModes.map((m)=>DropdownMenuItem(value:m,child:Text(modeLabels[m]!))).toList(),
                    onChanged:canChange?(m){if(m!=null)setState(()=>_mode=m);}:null,
                  ),
                  const SizedBox(height:16),
                  Text('Capital planificado: $_capital USD'),
                  Slider(value:_capital.toDouble(),min:100,max:300,divisions:200,label:'$_capital USD',
                      onChanged:canChange?(v)=>setState(()=>_capital=v.round()):null),
                  Text('Ventana planificada: $_window segundos'),
                  Slider(value:_window.toDouble(),min:30,max:300,divisions:270,label:'$_window s',
                      onChanged:canChange && _mode=='cancellation_window'?
                          (v)=>setState(()=>_window=v.round()):null),
                  const SizedBox(height:8),
                  FilledButton.icon(
                    onPressed:canChange && dirty?()=>_save(s):null,
                    icon:const Icon(Icons.save_outlined),
                    label:const Text('Guardar preferencias'),
                  ),
                ],
              )),
            ),
            const SizedBox(height:12),
            Card(child:Padding(padding:const EdgeInsets.all(16),child:Column(
              crossAxisAlignment:CrossAxisAlignment.start,
              children:[
                Text('Configuración efectiva',style:Theme.of(context).textTheme.titleMedium),
                const SizedBox(height:8),
                const Text('Límite de riesgo actual: 300 USD (no modificado).'),
                const Text('Flujo disponible: CLI manual, con controles previos.'),
                const Text('Automatización: deshabilitada.'),
                const Text('Trading real: deshabilitado.'),
                const SizedBox(height:6),
                Text('Revisión guardada: ${s.revision}'),
              ],
            ))),
          ],
          if(widget.notices!=null) ...[
            const SizedBox(height:14),
            OutlinedButton.icon(
              onPressed:()=>Navigator.of(context).push(MaterialPageRoute<void>(
                builder:(_)=>NoticeCenter(controller:widget.notices!))),
              icon:const Icon(Icons.notifications_outlined),
              label:const Text('Preferencias de notificación'),
            ),
          ],
          const SizedBox(height:12),
          const Text('Entorno de desarrollo por USB. No publiques el puerto 8001 en internet.',
              style:TextStyle(color:Color(0xffa4b4c5),fontSize:12)),
        ],
      ),
    );
  }
}
