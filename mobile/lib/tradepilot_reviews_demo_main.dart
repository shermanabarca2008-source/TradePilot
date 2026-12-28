import 'package:flutter/material.dart';
import 'tradepilot/reviews/api.dart';
import 'tradepilot/reviews/screen.dart';

void main()=>runApp(MaterialApp(
  debugShowCheckedModeBanner:false,
  title:'TradePilot DEMO',
  theme:ThemeData(colorScheme:ColorScheme.fromSeed(seedColor:const Color(0xff55d9bd),
    brightness:Brightness.dark),useMaterial3:true),
  home:const ReviewScreen(client:ReviewApi(demo:true),demo:true),
));
