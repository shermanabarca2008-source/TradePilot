import 'package:flutter/material.dart';
import '../models.dart';
import '../dashboard.dart' show localTime;
import 'api.dart';
import 'models.dart';

class ReviewAction extends StatelessWidget {
  const ReviewAction({super.key});
  @override
  Widget build(BuildContext context)=>IconButton(
    tooltip:'Revisar propuestas',icon:const Icon(Icons.fact_check_outlined),
    onPressed:()=>Navigator.of(context).push(MaterialPageRoute<void>(
      builder:(_)=>const ReviewScreen(client:ReviewApi()),
    )),
  );
}

class ReviewScreen extends StatefulWidget {
  const ReviewScreen({super.key,required this.client,this.demo=false});
  final ReviewClient client;
  final bool demo;
  @override
  State<ReviewScreen> createState()=>_ReviewScreenState();
}
class _ReviewScreenState extends State<ReviewScreen> {
  final _field=TextEditingController();
  String? _token, _error, _message, _filter;
  ReviewPage? _page;
  ReviewDetail? _detail;
  bool _busy=false, _stale=false;

  @override
  void dispose(){
    _token=null;
    _field.clear();
    _field.dispose();
    super.dispose();
  }

  Future<void> _run(Future<void> Function(String) action,{bool login=false}) async {
    if(_busy || !mounted) return;
    final token=login?_field.text.trim():_token;
    if(token==null || !ReviewApi.tokenPattern.hasMatch(token)) {
      setState(()=>_error='Introduce el token privado de 64 caracteres.');
      return;
    }
    setState((){_busy=true;_error=null;_message=null;});
    try {
      await action(token);
      if(!mounted)return;
      setState((){_token=token;_field.clear();_stale=false;});
    } catch(e) {
      if(!mounted)return;
      setState((){
        _error=e is ReviewFailure?e.message:'No se confirmó el estado Paper.';
        _stale=true;
        if(e is ReviewFailure && e.status==401) {
          _token=null;_field.clear();_page=null;_detail=null;
        }
      });
    } finally {
      if(mounted)setState(()=>_busy=false);
    }
  }

  Future<void> _load({bool login=false,int? before})=>_run((token) async {
    final result=await widget.client.list(token,state:_filter,before:before);
    if(mounted)setState((){_page=result;_detail=null;});
  },login:login);

  Future<void> _open(int id)=>_run((token) async {
    final result=await widget.client.detail(token,id);
    if(mounted)setState(()=>_detail=result);
  });

  Future<void> _decide(ReviewItem item,String action) async {
    if(_busy || _stale || !item.actions.contains(action))return;
    final ok=await showDialog<bool>(context:context,builder:(context)=>AlertDialog(
      title:Text(reviewActions[action]!),
      content:Text(action=='acknowledge'
        ? 'Registrar que viste la propuesta #${item.id} de ${item.symbol}. No autoriza ni envía una orden.'
        : 'Descartar la propuesta #${item.id} de ${item.symbol}. No cancela ninguna orden del bróker. Esta propuesta no se reactiva.'),
      actions:[
        TextButton(onPressed:()=>Navigator.pop(context,false),child:const Text('Volver')),
        FilledButton(onPressed:()=>Navigator.pop(context,true),child:const Text('Confirmar revisión')),
      ],
    ));
    if(!mounted || ok!=true || _stale)return;
    await _run((token) async {
      final result=await widget.client.decide(token,item,action);
      if(mounted)setState((){
        _detail=result;
        _page=null;
        _message='Revisión guardada. Ninguna orden enviada.';
      });
    });
  }

  Future<void> _refresh() async {
    final detail=_detail;
    if(detail!=null) {
      await _open(detail.item.id);
    } else {
      await _load();
    }
  }

  void _disconnect(){
    setState((){_token=null;_field.clear();_detail=null;_page=null;_error=null;_message=null;_stale=false;});
  }

  @override
  Widget build(BuildContext context){
    final p=_page;
    final d=_detail;
    final colors=Theme.of(context).colorScheme;
    final enabled=!_busy && !_stale;
    return Scaffold(
      appBar:AppBar(title:Text(widget.demo?'DEMO · Propuestas':'Revisión Paper'),actions:[
        if(_token!=null)IconButton(tooltip:'Actualizar revisión',onPressed:_busy?null:_refresh,icon:const Icon(Icons.refresh)),
        if(_token!=null)IconButton(tooltip:'Cerrar sesión',onPressed:_busy?null:_disconnect,icon:const Icon(Icons.lock_outline)),
      ]),
      body:ListView(padding:const EdgeInsets.all(16),children:[
        if(widget.demo) const Card(child:Padding(padding:EdgeInsets.all(12),child:Text(
          'DEMO AISLADA · Datos ficticios, reloj fijo y diario temporal. Sin cuenta real.'))),
        const Text('Revisar no es autorizar una compra o venta. No se envían órdenes desde esta pantalla.'),
        if(_busy)const LinearProgressIndicator(),
        if(_error!=null)Card(child:Padding(padding:const EdgeInsets.all(12),
            child:Text(_error!,style:TextStyle(color:colors.error)))),
        if(_message!=null)Card(child:Padding(padding:const EdgeInsets.all(12),child:Text(_message!))),
        if(_token==null)...[
          const SizedBox(height:12),
          TextField(controller:_field,obscureText:true,autocorrect:false,enableSuggestions:false,
            enabled:!_busy,decoration:InputDecoration(labelText:widget.demo?'Token DEMO':'Token local',
              border:const OutlineInputBorder()),onSubmitted:(_)=>_load(login:true)),
          const SizedBox(height:10),
          FilledButton(onPressed:_busy?null:()=>_load(login:true),child:const Text('Conectar revisión')),
        ] else if(d!=null)...[
          TextButton.icon(onPressed:_busy?null:()=>_load(),icon:const Icon(Icons.arrow_back),
              label:const Text('Volver a propuestas')),
          _detailCard(d,enabled),
        ] else ...[
          const SizedBox(height:12),
          DropdownButton<String>(isExpanded:true,value:_filter??'ALL',
            items:[const DropdownMenuItem(value:'ALL',child:Text('Todos los estados')),
              ...reviewStates.entries.map((e)=>DropdownMenuItem(value:e.key,child:Text(e.value)))],
            onChanged:_busy?null:(value){
              setState((){_filter=value=='ALL'?null:value;_page=null;});
              _load();
            }),
          if(p!=null)...[
            Text(p.paused?'Pausa activa · solo consulta':'Pausa inactiva · revisión local'),
            Text('Consulta: ${localTime(p.generated)}'),
            if(p.items.isEmpty)const Padding(padding:EdgeInsets.symmetric(vertical:24),
                child:Text('No hay propuestas en este filtro. No es necesario crear una operación para probar.')),
            for(final item in p.items)
              Card(child:ListTile(
                title:Text('${item.symbol} · ${item.direction=='ENTRY_REVIEW'?'Entrada':'Salida'}'),
                subtitle:Text('${reviewStates[item.state]} · #${item.id}\nVence: ${localTime(item.expires)}'),
                trailing:const Icon(Icons.chevron_right),
                onTap:enabled?()=>_open(item.id):null,
              )),
            if(p.next!=null) OutlinedButton(onPressed:enabled?()=>_load(before:p.next):null,
                child:const Text('Propuestas anteriores')),
            OutlinedButton(onPressed:_busy?null:()=>_load(),child:const Text('Volver a la primera página')),
          ],
        ],
        if(_stale && _token!=null) const Text('Estado sin confirmar. Actualiza antes de tomar otra decisión.'),
      ]),
    );
  }

  Widget _detailCard(ReviewDetail d,bool enabled) {
    final p=d.item;
    final estimate=optionalObject(p.evidence['reference_estimate']);
    return Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
      Text('${p.symbol} · #${p.id}',style:Theme.of(context).textTheme.headlineSmall),
      Text('${p.direction=='ENTRY_REVIEW'?'Candidato de entrada':'Candidato de salida'} · ${reviewStates[p.state]}'),
      Text('Vela cerrada: ${p.bar}'),
      Text('Vence: ${localTime(p.expires)}'),
      Text('Última consulta: ${localTime(d.generated)}'),
      if(d.paused)const Text('Pausa activa'),
      if(p.reserved)const Text('Existe una reserva de orden en el diario. La revisión está bloqueada. Consulta Órdenes.'),
      const SizedBox(height:12),
      Card(child:Padding(padding:const EdgeInsets.all(16),child:Column(crossAxisAlignment:CrossAxisAlignment.start,children:[
        Text('Evidencia histórica',style:Theme.of(context).textTheme.titleMedium),
        Text('Hipótesis: ${p.evidence['strategy_hypothesis']}'),
        Text('Resultado: ${p.evidence['risk_decision']}'),
        Text('Reglas: ${p.evidence['ruleset']}'),
        Text('Política: ${p.evidence['risk_policy_version']}'),
        for(final reason in stringList(p.evidence['reason_codes']))Text('• $reason'),
        if(estimate!=null)...[
          const SizedBox(height:8),
          Text('Precio de referencia: ${estimate['reference_close_usd']} USD'),
          Text('Límite estimado: ${estimate['notional_cap_usd']} USD'),
          Text('Pérdida estimada: ${estimate['estimated_loss_at_reference_distance_usd']} USD'),
          const Text('No es una cotización actual ni un tamaño de orden aprobado.'),
        ],
      ]))),
      if(p.actions.isEmpty)const Text('No hay acciones de revisión disponibles.'),
      for(final action in p.actions)
        Padding(padding:const EdgeInsets.only(top:8),child:action=='acknowledge'
          ?FilledButton.icon(onPressed:enabled?()=>_decide(p,action):null,icon:const Icon(Icons.check),
              label:Text(reviewActions[action]!))
          :OutlinedButton.icon(onPressed:enabled?()=>_decide(p,action):null,icon:const Icon(Icons.close),
              label:Text(reviewActions[action]!))),
      const SizedBox(height:14),
      Text('Historial de revisión',style:Theme.of(context).textTheme.titleLarge),
      if(p.olderAudit)const Text('Se muestran los últimos 20 cambios.'),
      for(final event in p.audit.reversed)
        ListTile(contentPadding:EdgeInsets.zero,title:Text(reviewStates[event['new_state']]!),
          subtitle:Text('${localTime(dateValue(event['at_utc']))} · ${event['reason']}')),
    ]);
  }
}
