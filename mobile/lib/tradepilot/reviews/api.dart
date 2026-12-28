import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/foundation.dart';
import '../models.dart';
import 'models.dart';

abstract class ReviewClient {
  Future<ReviewPage> list(String token,{String? state,int? before});
  Future<ReviewDetail> detail(String token,int id);
  Future<ReviewDetail> decide(String token,ReviewItem item,String action);
}

class ReviewApi implements ReviewClient {
  const ReviewApi({this.demo=false});
  final bool demo;
  static final tokenPattern=RegExp(r'^[0-9a-f]{64}$');
  Uri _uri(String path,[Map<String,String>? params])=>Uri(
    scheme:'http',host:'127.0.0.1',port:demo?8002:8001,
    path:'/mobile/v1/reviews$path',queryParameters:params);

  @override
  Future<ReviewPage> list(String token,{String? state,int? before}) async {
    final raw=await _request(_uri('',{
      'limit':'10', if(state!=null)'state':state, if(before!=null)'before_id':'$before',
    }),token);
    final page=ReviewPage.fromJson(raw,demo:demo);
    if(page.items.any((x)=>(state!=null && x.state!=state) || (before!=null && x.id>=before))) invalid();
    return page;
  }

  @override
  Future<ReviewDetail> detail(String token,int id) async =>
      ReviewDetail.fromJson(await _request(_uri('/$id'),token),demo:demo,expectedId:id);

  @override
  Future<ReviewDetail> decide(String token,ReviewItem item,String action) async =>
      ReviewDetail.fromJson(await _request(_uri('/${item.id}/decision'),token,item.decision(action)),
          demo:demo,expectedId:item.id,action:action);

  Future<Json> _request(Uri uri,String token,[Json? body]) async {
    if(!kDebugMode) throw const ReviewFailure('Disponible solo en desarrollo USB.');
    if(!tokenPattern.hasMatch(token)) throw const ReviewFailure('Introduce el token privado de 64 caracteres.');
    const timeout=Duration(seconds:10);
    const maxBytes=256*1024;
    final http=HttpClient()..connectionTimeout=timeout..findProxy=(_)=>'DIRECT';
    try {
      return await (() async {
        final req=body==null?await http.getUrl(uri):await http.postUrl(uri);
        req.followRedirects=false;
        req.headers.set(HttpHeaders.authorizationHeader,'Bearer $token');
        req.headers.set(HttpHeaders.acceptHeader,'application/json');
        if(body!=null) {
          req.headers.contentType=ContentType.json;
          req.write(jsonEncode(body));
        }
        final resp=await req.close();
        if(resp.statusCode!=200) {
          final code=resp.statusCode;
          final message=switch(code) {
            401=>'Token rechazado o revocado.',
            404=>'La propuesta ya no está disponible.',
            409=>'La propuesta cambió, venció o se encuentra bloqueada. Actualiza.',
            503=>'Diario local no disponible.',
            _=>'El servidor respondió HTTP $code.',
          };
          throw ReviewFailure(message,status:code);
        }
        if(resp.headers.contentType?.mimeType!='application/json' || resp.contentLength>maxBytes) invalid();
        final bytes=<int>[];
        await for(final chunk in resp) {
          if(bytes.length+chunk.length>maxBytes) invalid();
          bytes.addAll(chunk);
        }
        return object(jsonDecode(utf8.decode(bytes)));
      })().timeout(timeout);
    } on TimeoutException {
      throw const ReviewFailure('Tiempo agotado. Actualiza antes de repetir.');
    } on SocketException {
      throw const ReviewFailure('Sin conexión USB. Comprueba servidor y adb reverse.');
    } on HttpException {
      throw const ReviewFailure('No se pudo confirmar el estado.');
    } on FormatException {
      throw const ReviewFailure('Respuesta local inválida.');
    } finally {
      http.close(force:true);
    }
  }
}
