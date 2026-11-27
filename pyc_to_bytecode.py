#!/usr/bin/env python3
"""One-file CPython .pyc reader/disassembler, independent of the target Python.

Requires Python 3.8+ to run. Supports the known CPython 2.7 and 3.0--3.15
release formats; unknown magic numbers are rejected, never guessed.
No marshal, dis, opcode, xdis, target interpreter, subprocess or network calls.

    python pyc_to_bytecode.py module.pyc
    python pyc_to_bytecode.py module.pyc --json
    python pyc_to_bytecode.py module.pyc --raw -o module.bytecode

This reads bytecode and metadata; it does not execute or decompile the program.
Version-specific opcode facts are embedded data, not separate implementations.
"""
import argparse
import base64
from functools import lru_cache
import json
import math
from pathlib import Path
import struct
import sys
import zlib


# Compressed JSON containing only numerical opcode/operand tables. No code is
# loaded from this data. Historical facts and native CPython tables were checked
# during development; none of those tools are needed by this file at runtime.
_PROFILE_B85 = (
    'c-rlq>yz8Kk-+~I-BjIuxU3T54YHEd$uk^Vu|`rPjUTtQr<!b>#8-Z7+1{(9a{IquKL8Q{NsagRy{iwS9s&?W0$`)jKQ#Ey3;Anz'
    '(fsq`Pj~NMTr_XKeD&&+i`RF5efjxCW2F@0lZ&@syuWBJs%C%KY>$_lt9B-uE&L0IGuiAmhvVVtW~TVRN4vJ2>E`N|^9`k5Z*F(9'
    'x>-YlsG8gLV)y*G-Rzf#<r6rW2r29K;eu0SOxYY}LWP6N&H72Zg9H;2mf^T=9xTHtpSHW1tm5&_?dq`HuAa}Nh)Gw=Crh{iDZ4V8'
    'tJ~FPCRI#WTwTqijz|032Z!C_@-UMoN!nk+&)Ar7z1nPc-I-lXKJ0GWF4Z^7^>($mY>U!$m!1|^P}!^HW&5jYrbPHx%#;lO%9&E('
    'Up3RzFuV2`zoA8zAZA)-338@YmY`;)YOdN<d+1MMM4lpMM&>DUW>lU6=h5NBHw$Qb)7=}^sj=N*SE<HzX<b{HzN$iPn7)!iYuWCe'
    'xh-sewIQKv-_`!n^7=5dUHk4rLf6EL_0`OFt@~^P-|m_g5Bh85{$+jhuss}?2l(Gr&33n3ACB#_EgXq(1bH_zC&SUYeY#q%+nG~I'
    'Has0Or}Gk&*4J9Nbk|p0xOUfH5?;LPYYea6_0<JO9-f9>yLfzrZnvFz(L7xq9vv@N?P7fk$Ff;%7FUpYxmfLI9v<TMaJyR{pDb3l'
    '?ab?Dd9&T@4#)jr0p~JJ`>ef$gPX(5+vfSQU0ubZj&#BUIMd^q_f5OLI$lF1uAoUhJfXKsD0;bC?Dw-ew%&Si)6VLy?f4L%{q5rN'
    '@p0e&@wQ!GLXv8(;gO*VuXVFp?hnVsb_>5St4%o7;&6aW8&AcDE@VDjZ5}LEv)ae(m{3PO^$he<#Z>`nW)DiG5`0J(B`O*2;BdQL'
    ';js$GcrkFO!{NTgBNLABDG-(A6VWA!$~Bjpo9zOwij<*`6&!x2j>p%#%?+r=s`<n1%@!2s?&)H81qp%^me<E?XfbSJ=$3FM(3vrV'
    'G)b4PIDPS8zggWLP~B>3sq8e6YO+*32PB4T5A`KL)k5_gmTUL{>Q4fcE!;CyVmK7xuzhyfZlNwf(Q-oU3j%a2o%4EuH78>OhQqD}'
    '`4|-8Zn1>he6rXrb`STEA{ywbtK;?U`tq>ctRY1<H;cz@ni5-w^b#CvE^)cq>~D9NU_x7W3E@Vs+Fg4Mhq32`W6-hLkK*M(YH=yY'
    '$4?<q4vTVz3N?WbAROYebbvnGLf6<mganKEq$-7WaKT&r|KgL2zumpRd-qouf$It$7I;A5fq>@#`aX1c=;Y9^p(kSp#$Jnk75gW4'
    'O6-c*0kPX*U&H=|eG0n~_89CP*dMU<v9aL~$_bARjZKT~iA@N93L6fa3)=|(pqzwqvc@*TR>5|_n#bD43dTCciiAHXr)sQ3tTL=2'
    'tPJ?mSPOXLc*F1q<usHtP|iR(1LX{qGf>VzIRoVklrvDyKsgKLER?fQ&O$j0<t&u5P|iX*3*{`7b5PDfIS1t&lygwdK{*HI9F%iV'
    '&Otd3<vf)0P|ia+59K_R^H9!1IS=JLl!Imv&<+9`LO@FhXbJ&sA)qk?w1$A@5YQeH+CxHnNN5iU?IEE(B(#Tw_K?sX652yTdq`*x'
    'Ftgwf%0YWbXb%bPA)!4aw1<TDkkB3y+5_w{_=9rL9unF^LVHMP4+-rdp*<wDhlKW!&>j-nLqdB<Xb%bPA)!4aw1<TDkkB3y+CxHn'
    'NN5iU?IEE(B(#Tw_K?sX652yTdq`*x3GE@FJtVY;g!YieK*#+2?VI->pkG4IgQGWhuV3_?H0hh%DQ(gLEfjzC_Vc?}_~pJ^LF!-L'
    'y}*+s{Ra~N``rsHiFJ*AH|>{NVgB8p&_EsU)HPk`>o4x!(TOWO;fue+WkcVCoY!AmG@oAl77~B^JNWn=e*6o5{2u@CpO<g&=H7mo'
    '(?2iY)5jbV=tQ5t_~OIMw{PaJ?>>C~H%NJ~xVrcZ&U^Ry-(KKFLDHXJy!`^J>Ef$TF4V89-qt3|yEC>GJVepf2BkfRPT4C2pN)E;'
    'W#?!k&e1xYqg^;hi*Sy%;2iD0Iof=4wDaa@+s)COo1+CcN26_yHr9M*>!9Sq;P1kSmk!kqzvA#KV5`j0T$rO3FvlSshl`-*VN?!-'
    'cKd8NMhylh8iVFE=FCYk7MhTgEq%IXe%66!9r&}-f!~fEjQzLoqp2=br*)tDA#|TebRTNMME99q_c?s-J?V$9ZR~!$X$wjwRjFt5'
    '>#Tats^{yQVBf&}`ax8X%v6v_RgkZu3Nq0xK#tA2MqQ*j=Ruqk7V|lsSutnDaaJ6^=y@CVpYL$)rhf?Kp)%zm6XgMo*K?9NPMg>_'
    'ie9|4Dmbfxvnu$RsREs;0+px&B|24L$#T#>I-3{!JsA&Yjd0cozj%#+edFh*6-=fTbgC6hrxip;mv0t_-SSzFzD0t=i!4(SbY2hy'
    'HG&V;Fylb4?t}K480h}_`jV$3Mzez#i}jXBVAhJi{S;2Nc(7_qC`_#PfWF==^?JEp?s1}1C+PFYZeM)9d*<0Eib3L$&$(EwP#2_7'
    'wf~mtVQQbK!)&X+$+H$cYtge7{Rl0J{p6>nNo}S{O{z&<9W|*pQ7Np~o5KQe`yL;_xF)1ar6mA!;`s9sM32zQ7+homYB#KBfoCc%'
    'TEPV&$H(n+Ue94%R8OFx*AMZb8&PAuo;$0lvzq$(sVVG0-;t{NDXJ@%sVkeRt6F!4pCq(p!$Py0_V8$Pg--yhBR)Q>i?h1;IjRd='
    'eJARoR~bJ=wc#_hkuC<(LUmrGehEEJjoOFHb+?)lrbW2WmM2BmyxezA>on)IHgir(GEwP7n<p;Aw2Gj3I6iBgv(`ClooTHzs%@}O'
    'oYXi!GHp|5+Qz5aMw+N?v~PATt+}4*nms_g$S=5sOjr!aYufkwcE?kw-43;n;6;Mu8aiykYI)C#d0eyH)1r6bX%+cmx#nZpFY|#3'
    '8~z-+zb@I=G$-HEoSaE>@)^y^MKq_07i%{9Ii~NV*vN6Ty;|UEcdMJL<>djatKCC9G<?X}XSH`$duO$GuiCrUu#)1Nsk+mv2CGbO'
    ')v4Z6oi9kSgM8JlaZxns5A@e;(M3ZMBAC#H6e$%_9=Ff;Go?WxZ810yGy|%<&Fz76G^&`oCJSs$c2!i4@NmKpu7g%Yy~HOZ%6HZ)'
    'XT5UPD?fI<k}pRV>3U>cn|?jd<>K;DJCn`!cK_(OzFn<mT`=heR|zk+6t%3g#48N+U4Xq*q%PNonJv<8*Gmekc1d~?I@{&@BtMeD'
    '@H0Y<<>8Ns^txi?ZTyxU%cF0(JlwgzP2r0i)S5{Uc1Q(fOi{3XG<L`!V-0_z56TWX>_4ZhFk9_@R4PsYCEY&5YouU6sk>A%RIl3W'
    '1>E``W3&4x%j7I+@FiCPtqRBR>?8vtayhw9llO-mC#!s^=kbrX%ge_zWw?W&`MO+RZ)OTE;!#U6G0~t^E+##UDV}ZL2aC(c7~vUD'
    'R`)@pNe`=%RIr{83mD4+uh1gNqcG_fgMj+9{c3Z-h@d`&>g*BLx7JDQ>+#sfXKK?2Yld`=kJWaN!C!D`#AtHqK1)Yna#*g}p+WGP'
    'v9-xch1)PTb(r?&G%ic$h$Z8*#CVE2OI>fc*IJn+b0?w<HO!!T-echScGu?J6J`}L?ZM`D-T8K{?bG>=!&O>0$e@~}9|Ftc>1KDe'
    '=LqsPaSlTdhX-Z3J#2QP<yBW6?(p%`?A#bx9)i2UZUHOifU)9s;u{+bGS9P?``G0$;ylkov&+?GViI5Bt0Hs!hHwUXU%B;$9)9l{'
    'c6*@}_H?({;ye?+yFCUIjbqlqc-uc+a3J)3XWrxyBq8W}B9bJ@<%kl{bZAA=d^Z0j)Es1z_1YGVGnl91gjJRm&3X{O;75NBC&}y0'
    'nr+bW0+^{pvCab_Xs&GF_u%n|x%(}~YJ&#jFzFUoXT*@`K1SN*G15Mdkp`7jERe7AU!#EO;!dA$=|*+mHrwZjWohb9Hu?3grReWH'
    '`2lwA{`RH~N)lZHoIoCdej|Wnu<CZC7}J^PK}d2*LxPc-ru8}!IZYp`p6Wc&Kjvt|W~I{LcI&fUE0U}1LNT);)#bZf^dl!2#tr`('
    'Xb7lA+&f^8W^&&fx+c#0i_=pjDA$bVhR%<=Vl10`Kd6gh--hJ=Kwp%Zym12Pj4~tau;8m<&ePygI!~|8)2pAr^a^YD`<P-;Kl0N7'
    'qTOstCH+%#-^<&+pN@Td^RCRsZ}coxX^of_4>_dt+80W9)++qp+v1I!C3a$CX5F|7-%kv;2C5-wX2>9+lX;+O@Hy7>Y3S3^r=w3#'
    'pMnbsE+x1C%#N^CJbl*q34=d=3i^}{K3g!rlh7>So7lk}3(uk^0pl`0_%Nbkn<z}QXzY^^EF=rX0=@wKOXEdrw8crlsi6mfrHuki'
    'X%dhJIsr^&5}rj(0<2#WiUph#v;>&4BrFR@!buj21?Rbt=ULPwKy8x{B+%$0DZ{bk@1P~XGUUV1&gxAys5M~JCgEAsBw+ldX92H?'
    'q;E*u)g)lBB;guVL2ywdY7%f!H9m=ddimz=-9Mn~etNNf5W;(Z1)Y@-*Le7E@i5({3(|k{o0!47GGW*MZA>Z_>q6dtbXk4czsIy)'
    'd$U-=>~RN){~8lFc=W&Vh<2L7@AO}aKl}UN$D}x6hs1eIOLh^%tB%Rf==A>;4-@ACR>AKE>0B3s^g*QzN+h*2$Q!AqVVR`92ANsK'
    '4RW~#2g!X^4$s%u=^!ty+(Bkh%Y*z--H`qnyPAry(=_hX^xJ-@hOBYWSnzplpDkfN%^PXKRL#(TG-a@(o+dZqY4Q`ECQ;qvY8v+^'
    '1+S5w^flQNz9xspdb@klUL`)Hf#0bf^DYgXNS${{OnR5(w0EhyO5Pu;TQC|9eKVNJXI`he8JW>5-P|{wSHAi9xx5O$GBS~myHS-h'
    '_P8I_V7eX`y!LZ-t(u96y4KD8vve4EK4yvz1Jgb8Z5Xo#^JMLtk;yQOXE74t@MyPriX+=_CTWHqJ{<IN=N^uKxnB>5!nnm8&rEE;'
    '=UkYP!1&mu>=x^X<n`%N9zvzsFk{}|ZXtyyqPXdsb%XTaA9ATfuiJ5_Pl9faa{1sErq!D#Fi~G#U7@Q*O*;ae9XbM?OVYNx4P3|J'
    'IgZ?gd(hRR?m?ekW@yIM;y)Rf;aES&jSe<1hk2<p%}+TVy`6A8dYA85=*Rt#xOd2y!x6U*8F4Y9p>o1c@HO@oks^B8!bXD9C09t^'
    '-`ue?>Coxs<<Yg<_a8Ex`m@4tO<_7a3N{>iG^%W;#==*UcsM#|$)GknN6FBuVMcuycG7oY#e^>a9-j$cfOXTp0Cub3(1?$q;E+p4'
    'D@I&Ua`3Y|Xwl^*x|*CW6D4^*_+~LkiYPEV*W5$)<oFoo1}B%JCB2STqB#0(T7d_1$_6{p?)IjIA^qxDHXuwm^8$lrhw1345~0Vy'
    'gf%Y}9AYqu&C|(W1k>8Gbh6tgOnCF$wAa8)czD7rgaYQtd5LW2N|-^9<aWM6m|Txu89ziY?ap(%{Xk(dK3z-voWfjvx(GeAFq6+q'
    'M4Jny_rnY_!C=y#=kNh<Kq*a8SGc+BcjdJDu{f$qCspE{DxFaij;C+Q5mP#0r1*b1V(@028F$8T6;gcaX{StdsuYfyNr%jL?|>2a'
    'J7D6&HSLS3Q(uh8d@(xn#o)6N3-sDA`eIb#iy85}R3{uTp~#r;1wV7wi)T@jP@JeZQE?(VTTloV?7-1{7R_HkXA26;!m;497)~_o'
    '+%fFjG3?v{(-PVp>`DC8^l9i5z5{&>y%``JdwU$ac^tcW(9u${qora;OT~_siXAN#J6cfi_dNTBJUfKECxNCAs|Oh*J6Uw_u5>OJ'
    '>fCtolASK(U17Hh4BF^OfomqgP8N$r)!DCd_N)8=eid9D{o&oqH}7A5E>IUHMjpNxV6j?aRrjg1(R!AW>};N;<7*C3{Vn>1%~^g<'
    'owKa`%?4Rkwj?^s!Kv$$;u=7=E^hYQ_HwM`@D!}fVN%U#e>wab)W>3fk=B~bYfVnnTEWxDu7{@(<Sv=cCPNO+vp($eOK%Uo6-l#r'
    'zW0mZIm`E466vN(#`T*<j_iRTv!x~K9*39CeM05i9&EXA#|;+u_`*R^7w;s1@hp$k0lgdzO;F99X(@0&+$GMImfeI=$Kd2W^je(s'
    'bkWLGx!6;1XzaI$5I)%=Le%{m3uM1eR*KR6A*39-A*C8$@E<pGPxlO#CYzy4TWrrRUAp!b2IqXSE)3J<V%>_~9HK<J<*<_7J4lo&'
    'S6=CKt=`D87iIJJ94I#uNZu`Q;2xp!c`lj^@Hju%Y*uJCWN#$VvV5b7R>>Ppz@Qk$Rp?})AQ~BCvFF;QZynG+dCfq#D+j)TpxcZi'
    '^ktDptmpe~;2JEN92z|gi#KLCg^rH5bOvpLAMf$g+}*~mwm#Ow;u;yMq)_u1{ECZaFg`6`?qOB-G6#&~NSBvjAV>110BehPJAjRn'
    'zE%Qkl_U(r)@c+78ece1!@k~L-qN}#k?%?EdjH^X{}iXQmp0%VJd$@h;Ojf+-ocE^=e*9JT8;yDUN(V7CtSLqN@QU#siO^F<B@vI'
    'bh>WGCoB4LFI(?L@<W$Z=4VSzP*1u>>gt3~rOv!__|lL5WgE2`xVvhdtW2s++?^L+_>ru-#}|GKr~kDdy431=!v9uPBQCv4lrN#E'
    'WFH4mslwq`>9DY?GX0jq6>l%xJzJeymtF~y1}s&n2anzek}b0mRrbORku6F}{hu<;$iAZT*P@_zGkG5ix;4X!Ih*b3K5)WOBv<BH'
    '9LAkWir119uO(>@4oSPaOWNI?1L7rl&m?cNO5dez?FH>?FKA=?uz!c5?<)GPa$#H6IjueGclQusj}P8jeokAn&WF3o(*$Tv3(dMk'
    'WYs8GqkW79XpOcn8i#A<6g)H2^vswO_{>bN)i!Q)Nw)D5)C?zg6W9zVe0kQM{Ne1log!*ocrpBKE=iNHLPZ;fLh?=$H4M@l7U1D}'
    'MKOCLzzrv(1L8(=)B89aPF%Ax8}b|Tpw?3}^deIl+DdWBUB=3A`P~Vk*L$EpiuiS|=}Df3e(H%58*)<zAhyO8@m=*fH@0>jebzC#'
    'FB)ngELioS0=fmMK2$<nx9Q~&w+R@13f?BXE`ghXaVRkiLXY(}OQg3c!C;h8HUUFX&guk=LIs)=F!~hyPSj!m+eG~_v`y3}aGR+0'
    'DL5u-Gfl@tZBOGdQM)0`6Lre%ptZA(63<*umPvm=R@E38l$9vapseI58<dqA1#Pm@W1vk|W*m~r%1%*IS-H6ImyHowCCEos^$Bz*'
    'yYVu)m2S{1@1+|wv&9G9fH{m{(Qys{n(yi2`9AOj7(!z@O%Nmur7?lO=(=O-!V*T(n7~{IhSHdT&x@4RI5v|~Okgu9<q2#il^q91'
    'CAsQYNJ*@E7E+R`f+|%f$&NV1oa8+ett3_n7t*8r%ZxxQn6wP&)Ck>jCxB1Mrwa5{pG03JeHuep@;+Kv@~AQUHbqd{z$_DHlrW8i'
    '$s<e|VVVdtLzoT1L=fhEFwKKm9n9un3OB>$fdb}eFe!tH7|gw9v^EfCRWOx;=@ZPCV2T7YBbW=p{0HVdFx!Fo4NPKS-U4$Kn4iF`'
    '1g0V||A1Ks%rIa^0kenM_qco;X%Q~>og_=6L@A+3xc(W}EbAn25-WtNf^QsdGrc3aKE9p=BtiA1wUAtV&y%2*v9fBc6u85lAz?Mg'
    'sx9hCPtYUdBRoQf+1Fx6(`09ejWQ&Z4C8QABB+Eg4bf1FnKJ&w%&6p70WoFI6dVWT3FXTP9b^ukup$i~mO;`XBqz`cXAB5I;Rz-o'
    'Q7HaD2+hK<uq<4|q=h+)A*-8LxEivhafLq^%_KAn!@{y~EIf;v1emKN1PeZk<FhzEi{rC6K8xeCI6jNxvv@v>=d*x;hmi$f(vi?C'
    ';4C#6Yb0EQEElXY5;X}hzetD%0|&s$BB5Al7KVjo;aGSUH3~FNNC*~^g=%U+<^>62X=pr<K$upOeIO{Z09lzQBY>p{QZ~q#VPGc#'
    'ZB)^qO~SHpEIf;v1PsEcPH@a+iA2qv3D}u{oe9{PfPLEptSp3ilobQrBO}XSMj+C+5m@OGMwYF5ju4=|fv$Bx0ycF2m(*(*((VfC'
    '<qPUn_l&Db7?&6_E?F`zHNv=b%D7C*xNOh30{kMs&G;VZvKnDrBk#YI`TMb@Dp{7!Se7YSmMvM9bi}fxZ_uDPz{%D#nY~L>u?w0m'
    'GaxU5T(X2*DurBn1ag@Ia@jG+m9KqQd59`PuMTom1>_O~$R$(ArN$taP9ax(O*Xg0X2n}IckGKHmrEg+Pas!Myclv-1>_Pr<dOk$'
    'jjRbZBTGUf_<GC>%@d&IGN47YD+OAn4nV6K04<RNEm;69l>;qZ0xgpREt>%?mjNy73)BoIV$QRwglCm;;$S*vJWJ&~OGln%N}gp;'
    '@+_D0ESJC27MGr<JgZ81mWVv-=4KN-2a9#Tx;$_$m2s~0HRCDtN;y}GzaDIMq`%xC?Kmvthk&de1!SWXEC4cb3XsVhkf{`qg<IR-'
    'gkC#~PDa#`ODt}O2+gGk&G!hc&JbEjz`|1ZN{p;aujCX(Q)3iO4=9>RD4LDXEP3lOx%nobS)D<%%*&Thu?Wp%GfKb)&`eK4GgCq{'
    'n?o}fp_$L1Sv`bivRIBUeFvaqJr1B$H3p!Rm;z8LMN@HOM0JWvsc9;u3M$nDCS`{?9b-~%nAu|{<tK7kn<LR1<aZ=WSHsK%Mrm;Z'
    'qiH#b(PB{4IK<NW9*7l#qQ)VXwxbYByD^BR{rwP2*8_-Usv*QOA`WEv)-)oFh?v2|h<p|?i4Jwbzv6(H@vpcPWQu>qWg#EOzl^_+'
    'f0_CO|FYFM|BCyo7yK(C%dDu%_*cY|9si0XGV(8LNBEa@1O8?GfPdL~gnzke$iHBC&iR)sW7W{fQ}QpT2mGrXuaAGgZap?=bA}t@'
    'vMgeZ(zp$wJr;ZzZ22sZY?7<_6Z=_-v9Pj)tBpmLb@a=td$^j{BV5g!`?;F8AH~&#AC0&Zeh_je{CLcrh?WB{0b7FQvpZlPtwoyN'
    'rONSew_1&cyLBc+LE$=FIizstsmmxF`t16^tJ<FmpsVX4g{!Iw3Rj6S3RlS~3J2!KD21zZLE$QsQ@F|&6s~dwg{yo{;i`Iq!ij2%'
    '!U=JT!U<fbf{w^J`61`zhMbcZa!yXjIr$*x<bs@&2XapS$2oZ)G15#=@j5dkLOl5`(O*LH+!RkM>0gGwRDBYE6#y`q`D$@rXqJ}u'
    '!ZEGxgJUHOoCu{e6QOkWB;ItV0OklY?Pp~JFgW0wW#}4HOd}>JW{C-h6tl#HC5kk~O2`Zu>e(-k8g{XCKE$Wh6ZCK_CQTKa0{J8i'
    '4XcJKg{#1)w`9Y$@wLD?Q+lYz>m<301S2w!#Cs7vLxcvv+K)9ptgjG@$D0a`5k(t`qOHFrqG-MzQT#>(F+49nE|#bo45@?}APSi9'
    'kq|5-3oZf*pM+sySvVG+1)oLpSu~$T^I1S!Vtgj3L=uLDW#L$O7BvabK_o<Dm~k4$n}+cw2Ya&Mvlu>$;j<V%i{-N*;*`udB{NRR'
    'j8ih><RCL+nQ>ZXoR%4<W5(&oCZ-L{Bn!ntvoH<Eld^CPZea$7D~Xx}*qywu84JlmvCu3G3(JDf;`uC|&r(;+Dm%u>d!Mn;4efkp'
    'SYSM!CxeM}P>owORb&;RL`#UJXfXU0EFBU|C&7v#VOUrej)iA|=cyTUl0-aNpRwc_OMd@YvTG^OsF3vOXGALBfAQk;mpFWVdT~6y'
    'c=O@KyW<gZ;s3wC{1E=VOVjT{#+h=SDd%Todc1!72JYma7w`Y^`cH4sidnpW|Kc6K0jGWU?(MsauRclg)^9&7Uw`rH#cS+Se;z6D'
    ';Y-NPlkQ%<DiYrO<KnA;So1eKi}cmb*4pIN&K-F4L&7NP5yDvIgi(})QD%fum4s0b2%}-bXj8)IQo<N^pW%63-4n*DB#a^@jB<o9'
    's)8`;F~Vqa!e|S^*iE?+K4yeb)dRv<rG!z85yo_nWv#{uqs|DUNeQD(38TvhV^1HMFm?bk5XLGHMlnJd<p^O^Jz>-tVKg~mv?XD5'
    'Oc)70W`xnyIbo~{!YFdWC`-bqa>AIsIVpc}65_{#FuI&D+J2ROd=Ys<7^@!EgDscQMw!z_6=|a`X`?ww8*M=wT}~T)MjKOiWrrRI'
    'v{7WVQD(GJrL<9x(?&Bw8|}x?#veyGUQZi!K^x7GHrkXnx}G-rJYcULg^kr1Y!p+lQI5ezHGqvefsH1@Mw`G!Hw_zo9-&v~u(2v&'
    'qsU>SoPv#N5;p1*HkuqZ+6Wt61{?iIgkD|1#uy_v0BE;8UX!QznVRNj`XoOy_wh4(lApP8e&$E{S$#i0i?A%^XF+wh&jt`FYH-L('
    'Nm)kP^b~0`L(*n*(&kdq=Eq1|eVVjI`1Nt5Eq~?k7-_Te6lqfvq)m^LHZwxnY);x-N!olt+UgO~Mz|~|Z5XCkkTwj`8<I9PLfUjm'
    '+RT8o*&%6jL(-N+s6APN9Uo%r;+O|Nx4I@bM3>SP^J0wB!Dus1=`zw4o{0=@ouYIZ@S3J{_7tUarzxF3Md|AMqTi~q=r{2Z(QoqO'
    'C|wrV*HgMIq>m|G7RHxSIy=GL+&FjhQ{1hdj()4k=r@riP)8s<)>~v87^l)GIgU#2IvP5ZPK3=>b_CeDDPZSEfn7ZrHdjrA&51H>'
    'P8MNvstlXcW!Rj_ft|2Zz|KtqJAX24PEFx9J&D`QByO{lxb0N5nK~J5R>HUxx81uFqP{;CP2U@frqxH`Ha&sc%t_p4PvJIq8n^lT'
    '!U^k9+*VEDHgPX*lc#Z;8txNGyGIt=ksy~tLkm5EmoS89R8GP?clOI=b3VMp!%sx^jqMjHM_$<BMbGB2f~aajEu?p4!u9d>FeB^O'
    '+(fk`capHVimHoPU&7`rwn10vgDMN}EYWTX&FK!!xgQ+OMf2txQo8cF8g63wy@R_MYpasrNhWxb37%wvCz;?$CU}wwo@9b2nczt#'
    'c#;X8WP&G|;7KNUk_jGdzsf>4xZx@iyow24#RRWnf>$xYtC-+b9Hq!Xip=jS=68zuonn5cnBP^*?<(eZyb+|~jUY)#7JL@VS7P}}'
    'EMJM`vsgY0@;lA^PIHW+<`_l8F^Y!FZ+tru7~Lc+3&+B<s0s0b;p~{-;qI|u8<S8Cy|75LFf1$!$HKFyNnng(P4*-S$%4;P^I2*>'
    '3mAFyZX?Hn_sy*7tt7<mPzO~aNZg6jknzP*2WcAA8)#UubV2$CpJy<ZP=IBG;2jJh5|V{tp;;Ifa2|RIk_!@<qCYdgGxIw$zcceY'
    'Grw=b{L+M1FTpy@Qr^Gdg#WpF^(9zbZ@zr>DmlDJ^FF-$@<np^m%CT*)8o1L>a(xD`afwvfvN'
)


class PycError(ValueError):
    """Malformed, unsupported or resource-limited input."""


class Limits:
    def __init__(self, max_bytes=64 * 1024 * 1024, max_items=1_000_000,
                 max_depth=200, max_refs=1_000_000, max_integer_digits=65536,
                 max_instructions=1_000_000):
        self.max_bytes, self.max_items, self.max_depth = max_bytes, max_items, max_depth
        self.max_refs, self.max_integer_digits = max_refs, max_integer_digits
        self.max_instructions = max_instructions


class Symbol:
    def __init__(self, name, kind='builtin'):
        self.name, self.kind = name, kind

    def __repr__(self):
        return self.name

    def __eq__(self, other):
        return isinstance(other, Symbol) and (self.name, self.kind) == (other.name, other.kind)

    def __hash__(self):
        return hash((self.name, self.kind))


class SliceInfo:
    """Portable slice: older hosts cannot hash native slices."""
    def __init__(self, start, stop, step):
        self.start, self.stop, self.step = start, stop, step

    def __repr__(self):
        return 'slice(%r, %r, %r)' % (self.start, self.stop, self.step)

    def __eq__(self, other):
        return isinstance(other, SliceInfo) and (self.start, self.stop, self.step) == (other.start, other.stop, other.step)

    def __hash__(self):
        return hash((self.start, self.stop, self.step))


class FrozenDict:
    """Portable marshal-v6 mapping; no Python 3.15 builtins are required."""
    def __init__(self):
        self._items = {}

    def items(self):
        return self._items.items()

    def __getitem__(self, key):
        return self._items[key]

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)

    def __repr__(self):
        return 'frozendict(%r)' % self._items

    def __eq__(self, other):
        return isinstance(other, FrozenDict) and self._items == other._items

    def __hash__(self):
        return hash(frozenset(self._items.items()))


class CodeInfo:
    def __init__(self, version):
        self.version = version
        for name in ('argcount', 'posonlyargcount', 'kwonlyargcount', 'nlocals',
                     'stacksize', 'flags', 'firstlineno'):
            setattr(self, 'co_' + name, 0)
        for name in ('code', 'localspluskinds', 'lnotab', 'linetable', 'exceptiontable'):
            setattr(self, 'co_' + name, b'')
        for name in ('consts', 'names', 'varnames', 'cellvars', 'freevars', 'localsplusnames'):
            setattr(self, 'co_' + name, ())
        self.co_name = self.co_qualname = self.co_filename = ''


class PycFile:
    def __init__(self, version, magic, flags, header_size, timestamp, source_size, source_hash, code):
        self.version, self.magic, self.flags, self.header_size = version, magic, flags, header_size
        self.timestamp, self.source_size, self.source_hash, self.code = timestamp, source_size, source_hash, code

    @property
    def python_version(self):
        return '%d.%d' % self.version


class Instruction:
    def __init__(self, offset, start_offset, opcode, opname, arg, argval, argrepr, size,
                 cache_entries=0, target=None, line=None, positions=(None,) * 4,
                 is_jump_target=False, flags=None):
        self.offset, self.start_offset, self.opcode, self.opname = offset, start_offset, opcode, opname
        self.arg, self.argval, self.argrepr, self.size = arg, argval, argrepr, size
        self.cache_entries, self.target, self.line = cache_entries, target, line
        self.positions, self.is_jump_target = positions, is_jump_target
        self.flags = {} if flags is None else flags


@lru_cache(maxsize=1)
def _profile_data():
    return json.loads(zlib.decompress(base64.b85decode(_PROFILE_B85)).decode('utf-8'))


@lru_cache(maxsize=None)
def _profile(version):
    raw = _profile_data()['%d.%d' % version]
    names = dict(_profile(tuple(map(int, raw['base'].split('.'))))['names']) if raw['base'] else {}
    for item in raw['ops'].split():
        number, name = item.split(':', 1)
        if name == '-':
            names.pop(int(number), None)
        else:
            names[int(number)] = name
    result = dict(raw, names=names)
    # Historical table sources spell this label with a hyphen; CPython's dis
    # and the exception-matching protocol use the space-separated spelling.
    result['cmp'] = tuple('exception match' if item == 'exception-match' else item for item in raw['cmp'])
    for category in ('hasarg', 'const', 'name', 'local', 'free', 'jrel', 'jabs', 'compare'):
        result[category] = frozenset(map(int, raw[category].split()))
    result['caches'] = {name: int(count) for name, count in (item.split(':') for item in raw['caches'].split())}
    result['deopt'] = {int(number): int(base) for number, base in (item.split(':') for item in raw['deopt'].split())}
    return result


def supported_versions():
    return tuple(_profile_data())


def _magic_versions():
    result = {data['magic']: tuple(map(int, version.split('.'))) for version, data in _profile_data().items()}
    result[3351] = (3, 5)  # CPython 3.5.2+, same opcode identities, new magic.
    return result


def version_from_magic(magic):
    """Identify a known CPython magic (four bytes, low 16 bits, or full int).

    This reads no payload and never falls back to the running Python version.
    """
    if isinstance(magic, (bytes, bytearray, memoryview)):
        if len(magic) != 4 or bytes(magic[2:]) != b'\r\n':
            raise PycError('invalid or truncated .pyc magic')
        number = struct.unpack_from('<H', magic)[0]
    elif isinstance(magic, int) and not isinstance(magic, bool):
        if not 0 <= magic <= 0xffff and magic >> 16 != 0x0a0d:
            raise PycError('invalid .pyc magic integer')
        number = magic & 0xffff
    else:
        raise PycError('magic must be four bytes or an integer')
    version = _magic_versions().get(number)
    if version is None:
        raise PycError('unsupported CPython magic %d (0x%04x)' % (number, number))
    return '%d.%d' % version


_NULL = object()
_UNSET = object()


class _Forward:
    """An immutable marshal value being read before a back-reference to it."""
    def __init__(self):
        self.value = _UNSET


class _MarshalReader:
    """Read values into ordinary data, never into a host types.CodeType."""
    def __init__(self, data, version, offset, limits):
        self.data, self.version, self.offset, self.limits = data, version, offset, limits
        self.refs, self.interned = [], []
        self.objects = 0

    def fail(self, message):
        raise PycError('%s at file offset 0x%x' % (message, self.offset))

    def take(self, count):
        if count < 0 or count > self.limits.max_bytes or count > len(self.data) - self.offset:
            self.fail('truncated or invalid length')
        result = self.data[self.offset:self.offset + count]
        self.offset += count
        return result

    def number(self):
        return struct.unpack('<i', self.take(4))[0]

    def count(self):
        value = self.number()
        if not 0 <= value <= self.limits.max_items:
            self.fail('container/count limit exceeded')
        return value

    def text(self, value):
        if isinstance(value, bytes):
            return value.decode('utf-8', 'surrogateescape')
        if not isinstance(value, str):
            self.fail('expected a text field')
        return value

    def names(self, value):
        if not isinstance(value, tuple):
            self.fail('expected a tuple of names')
        return tuple(self.text(name) for name in value)

    def byte_field(self, value):
        if not isinstance(value, bytes):
            self.fail('expected a byte string')
        return value

    def read_code(self, slot, depth):
        code = CodeInfo(self.version)
        code._limits = self.limits
        if slot is not None:
            self.refs[slot] = code
        code.co_argcount = self.count()
        if self.version >= (3, 8):
            code.co_posonlyargcount = self.count()
        if self.version >= (3, 0):
            code.co_kwonlyargcount = self.count()
        if self.version < (3, 11):
            code.co_nlocals = self.count()
        code.co_stacksize, code.co_flags = self.count(), self.number()
        code.co_code = self.byte_field(self.read(depth + 1))
        constants = self.read(depth + 1)
        if not isinstance(constants, tuple):
            self.fail('code constants are not a tuple')
        code.co_consts = constants
        code.co_names = self.names(self.read(depth + 1))
        if self.version >= (3, 11):
            code.co_localsplusnames = self.names(self.read(depth + 1))
            code.co_localspluskinds = self.byte_field(self.read(depth + 1))
            if len(code.co_localsplusnames) != len(code.co_localspluskinds):
                self.fail('localsplus names/kinds length mismatch')
            pairs = tuple(zip(code.co_localsplusnames, code.co_localspluskinds))
            code.co_varnames = tuple(name for name, kind in pairs if kind & 0x20)
            code.co_cellvars = tuple(name for name, kind in pairs if kind & 0x40)
            code.co_freevars = tuple(name for name, kind in pairs if kind & 0x80)
            code.co_nlocals = len(code.co_varnames)
        else:
            code.co_varnames = self.names(self.read(depth + 1))
            code.co_freevars = self.names(self.read(depth + 1))
            code.co_cellvars = self.names(self.read(depth + 1))
        code.co_filename, code.co_name = self.text(self.read(depth + 1)), self.text(self.read(depth + 1))
        code.co_qualname = self.text(self.read(depth + 1)) if self.version >= (3, 11) else code.co_name
        code.co_firstlineno = self.count()
        table = self.byte_field(self.read(depth + 1))
        if self.version >= (3, 10):
            code.co_linetable = table
        else:
            code.co_lnotab = table
        if self.version >= (3, 11):
            code.co_exceptiontable = self.byte_field(self.read(depth + 1))
        if code.co_posonlyargcount > code.co_argcount or len(code.co_varnames) != code.co_nlocals:
            self.fail('invalid code argument/local counts')
        arguments = code.co_argcount + code.co_kwonlyargcount + bool(code.co_flags & 4) + bool(code.co_flags & 8)
        if code.co_flags < 0 or arguments > code.co_nlocals:
            self.fail('argument slots exceed code locals')
        if self.version >= (3, 6) and len(code.co_code) % 2:
            self.fail('odd-length wordcode')
        return code

    def read(self, depth=0):
        value = self._read(depth)
        return self._resolve(value) if depth == 0 else value

    def _resolve(self, root):
        """Materialize immutable values before filling mutable back-references.

        Deferring list/dict/code children lets tuple -> list -> tuple retain its
        identity without ctypes, a native CodeType, or rebuilding cyclic tuples.
        A direct immutable-only cycle is still explicitly unsupported.
        """
        memo, active, pending = {}, set(), []

        def materialize(value, depth=0):
            if depth > self.limits.max_depth:
                self.fail('reference resolution nesting limit exceeded')
            if isinstance(value, _Forward):
                if value.value is _UNSET:
                    self.fail('unresolved marshal reference')
                return materialize(value.value, depth)
            key = id(value)
            if key in active:
                self.fail('recursive immutable-only reference')
            if key in memo:
                return memo[key]
            if isinstance(value, CodeInfo):
                memo[key] = value
                pending.append(('code', value, value.co_consts))
                return value
            if isinstance(value, (list, dict, set)):
                memo[key] = value
                snapshot = tuple(value.items()) if isinstance(value, dict) else tuple(value)
                pending.append(('dict' if isinstance(value, dict) else 'list' if isinstance(value, list) else 'set', value, snapshot))
                return value
            if not isinstance(value, (tuple, frozenset, SliceInfo, FrozenDict)):
                return value
            active.add(key)
            if isinstance(value, (tuple, frozenset)):
                old = tuple(value)
                items = tuple(materialize(item, depth + 1) for item in old)
                result = value if all(a is b for a, b in zip(old, items)) else (
                    frozenset(items) if isinstance(value, frozenset) else items)
            elif isinstance(value, SliceInfo):
                old = value.start, value.stop, value.step
                items = tuple(materialize(item, depth + 1) for item in old)
                result = value if all(a is b for a, b in zip(old, items)) else SliceInfo(*items)
            else:
                result = FrozenDict()
                result._items.update((materialize(k, depth + 1), materialize(v, depth + 1)) for k, v in value.items())
            active.remove(key)
            memo[key] = result
            return result

        result = materialize(root)
        cursor = 0
        while cursor < len(pending):
            kind, value, old = pending[cursor]
            cursor += 1
            if kind == 'code':
                value.co_consts = materialize(old)
            elif kind == 'list':
                value[:] = [materialize(item) for item in old]
            elif kind == 'set':
                value.clear()
                value.update(materialize(item) for item in old)
            else:
                value.clear()
                value.update((materialize(k), materialize(v)) for k, v in old)
        return result

    def _read(self, depth=0):
        if depth > self.limits.max_depth:
            self.fail('marshal nesting limit exceeded')
        self.objects += 1
        if self.objects > self.limits.max_items:
            self.fail('marshal object limit exceeded')
        byte = self.take(1)[0]
        tag, flagged = chr(byte & 0x7f), bool(byte & 0x80)
        slot, forward = None, None
        if flagged:
            if len(self.refs) >= self.limits.max_refs:
                self.fail('marshal reference limit exceeded')
            slot = len(self.refs)
            self.refs.append(_UNSET)
        if tag == 'c':
            value = self.read_code(slot, depth)
        elif tag in ('N', 'F', 'T', '.', 'S', '0'):
            value = {'N': None, 'F': False, 'T': True, '.': Ellipsis,
                     'S': Symbol('StopIteration', 'singleton'), '0': _NULL}[tag]
        elif tag in ('r', 'R'):
            index = self.number()
            table = self.refs if tag == 'r' else self.interned
            if not 0 <= index < len(table) or table[index] is _UNSET:
                self.fail('invalid or recursive immutable reference')
            value = table[index]
        elif tag in ('i', 'I'):
            value = self.number() if tag == 'i' else struct.unpack('<q', self.take(8))[0]
        elif tag == 'l':
            signed_count = self.number()
            if abs(signed_count) > self.limits.max_integer_digits:
                self.fail('integer digit limit exceeded')
            digits = self.take(2 * abs(signed_count))
            value = 0
            for index in range(abs(signed_count) - 1, -1, -1):
                digit = struct.unpack_from('<H', digits, index * 2)[0]
                if digit > 0x7fff:
                    self.fail('invalid marshal long digit')
                value = (value << 15) | digit
            if signed_count < 0:
                value = -value
        elif tag in ('g', 'y'):
            values = struct.unpack('<d' if tag == 'g' else '<dd', self.take(8 if tag == 'g' else 16))
            value = values[0] if tag == 'g' else complex(*values)
        elif tag in ('f', 'x'):
            values = [float(self.take(self.take(1)[0]).decode('ascii')) for _ in range(1 if tag == 'f' else 2)]
            value = values[0] if tag == 'f' else complex(*values)
        elif tag in ('s', 't', 'u', 'a', 'A', 'z', 'Z'):
            length = self.take(1)[0] if tag in ('z', 'Z') else self.number()
            raw = self.take(length)
            if tag == 's' or tag == 't' and self.version < (3, 0):
                value = raw
            else:
                value = raw.decode('ascii' if tag in ('a', 'A', 'z', 'Z') else 'utf-8', 'surrogatepass')
            if tag in ('t', 'A', 'Z'):
                if len(self.interned) >= self.limits.max_refs:
                    self.fail('interned-string reference limit exceeded')
                self.interned.append(value)
        elif tag in ('(', ')', '[', '<', '>'):
            count = self.take(1)[0] if tag == ')' else self.count()
            if tag == '[':
                value = []
                if slot is not None:
                    self.refs[slot] = value
                value.extend(self.read(depth + 1) for _ in range(count))
            elif tag == '<':
                value = set()
                if slot is not None:
                    self.refs[slot] = value
                for _ in range(count):
                    value.add(self.read(depth + 1))
            else:
                if slot is not None:
                    forward = _Forward()
                    self.refs[slot] = forward
                items = tuple(self.read(depth + 1) for _ in range(count))
                value = frozenset(items) if tag == '>' else items
        elif tag == '{' or tag == '}' and self.version >= (3, 15):
            value = FrozenDict() if tag == '}' else {}
            items = value._items if isinstance(value, FrozenDict) else value
            if slot is not None:
                self.refs[slot] = value
            for _ in range(self.limits.max_items):
                key = self.read(depth + 1)
                if key is _NULL:
                    break
                items[key] = self.read(depth + 1)
            else:
                self.fail('dictionary item limit exceeded')
        elif tag == ':' and self.version >= (3, 14):
            if slot is not None:
                forward = _Forward()
                self.refs[slot] = forward
            value = SliceInfo(self.read(depth + 1), self.read(depth + 1), self.read(depth + 1))
        else:
            self.fail('unknown marshal tag %r' % tag)
        if forward is not None:
            forward.value = value
        if slot is not None:
            self.refs[slot] = value
        return value


def parse_pyc(data, limits=Limits()):
    """Parse .pyc bytes without loading any target interpreter or code type."""
    if len(data) > limits.max_bytes:
        raise PycError('file size limit exceeded')
    if not isinstance(data, bytes):
        data = bytes(data)
    if len(data) < 8 or data[2:4] != b'\r\n':
        raise PycError('invalid or truncated .pyc magic/header')
    magic = struct.unpack_from('<H', data)[0]
    version = _magic_versions().get(magic)
    if version is None:
        raise PycError('unsupported CPython magic %d (0x%04x)' % (magic, magic))
    size = 16 if version >= (3, 7) else 12 if version >= (3, 3) else 8
    if len(data) < size:
        raise PycError('truncated Python %d.%d header' % version)
    flags, timestamp, source_size, source_hash = 0, None, None, None
    if version >= (3, 7):
        flags = struct.unpack_from('<I', data, 4)[0]
        if flags not in (0, 1, 3):
            raise PycError('invalid PEP 552 flags %d' % flags)
        if flags & 1:
            source_hash = data[8:16]
        else:
            timestamp, source_size = struct.unpack_from('<II', data, 8)
    else:
        timestamp = struct.unpack_from('<I', data, 4)[0]
        if size == 12:
            source_size = struct.unpack_from('<I', data, 8)[0]
    reader = _MarshalReader(data, version, size, limits)
    try:
        code = reader.read()
    except PycError:
        raise
    except (ValueError, TypeError, OverflowError, struct.error) as error:
        raise PycError('invalid marshal data at 0x%x: %s' % (reader.offset, error)) from error
    if not isinstance(code, CodeInfo):
        raise PycError('.pyc payload is not a code object')
    if reader.offset != len(data):
        raise PycError('trailing data after code object at 0x%x' % reader.offset)
    return PycFile(version, magic, flags, size, timestamp, source_size, source_hash, code)


def load_pyc(path, limits=Limits()):
    with open(path, 'rb') as file:
        data = file.read(limits.max_bytes + 1)
    return parse_pyc(data, limits)


def _varint(data, offset, little=False):
    value, shift = 0, 0
    for _ in range(11):
        if offset >= len(data):
            raise PycError('truncated metadata varint')
        byte = data[offset]
        offset += 1
        if little:
            value |= (byte & 63) << shift
            shift += 6
        else:
            value = (value << 6) | (byte & 63)
        if not byte & 64:
            return value, offset
    raise PycError('metadata varint overflow')


def exception_entries(code):
    data, offset, result = code.co_exceptiontable, 0, []
    while offset < len(data):
        start, offset = _varint(data, offset)
        length, offset = _varint(data, offset)
        target, offset = _varint(data, offset)
        flags, offset = _varint(data, offset)
        result.append({'start': start * 2, 'end': (start + length) * 2,
                       'target': target * 2, 'depth': flags >> 1, 'lasti': bool(flags & 1)})
    return result


def location_ranges(code):
    """Byte ranges and PEP 657 spans, or line-only spans for older formats."""
    if code.version < (3, 10):
        data, address, line = code.co_lnotab, 0, code.co_firstlineno
        if len(data) % 2:
            raise PycError('truncated lnotab')
        result = []
        for index in range(0, len(data), 2):
            end = address + data[index]
            if end > address:
                result.append((address, end, (line, line, None, None)))
            delta = data[index + 1]
            if code.version >= (3, 6) and delta >= 128:
                delta -= 256
            line += delta
            address = end
        if address < len(code.co_code):
            result.append((address, len(code.co_code), (line, line, None, None)))
        return result
    if code.version == (3, 10):
        data, address, line, result = code.co_linetable, 0, code.co_firstlineno, []
        if len(data) % 2:
            raise PycError('truncated 3.10 line table')
        for index in range(0, len(data), 2):
            delta = data[index + 1]
            delta = delta - 256 if delta >= 128 else delta
            if delta != -128:
                line += delta
            end = address + data[index]
            if end > address:
                actual = None if delta == -128 else line
                result.append((address, end, (actual, actual, None, None)))
            address = end
        return result
    data, offset, address, line, result = code.co_linetable, 0, 0, code.co_firstlineno, []
    while offset < len(data):
        head = data[offset]
        offset += 1
        if not head & 128:
            raise PycError('invalid location-table entry')
        form, units = (head >> 3) & 15, (head & 7) + 1
        if form < 10:
            if offset >= len(data):
                raise PycError('truncated short location')
            byte = data[offset]
            offset += 1
            column = form * 8 + (byte >> 4)
            span = line, line, column, column + (byte & 15)
        elif form < 13:
            if offset + 2 > len(data):
                raise PycError('truncated one-line location')
            line += form - 10
            span = line, line, data[offset], data[offset + 1]
            offset += 2
        elif form < 15:
            delta, offset = _varint(data, offset, True)
            line += -(delta >> 1) if delta & 1 else delta >> 1
            if form == 13:
                span = line, line, None, None
            else:
                end_line, offset = _varint(data, offset, True)
                column, offset = _varint(data, offset, True)
                end_column, offset = _varint(data, offset, True)
                span = line, line + end_line, column - 1 if column else None, end_column - 1 if end_column else None
        else:
            span = None, None, None, None
        end = address + units * 2
        result.append((address, end, span))
        address = end
    return result


def _at(values, index, category, offset):
    if not 0 <= index < len(values):
        raise PycError('%s index %d out of range at bytecode offset %d' % (category, index, offset))
    return values[index]


def _display(value, depth=0, active=frozenset()):
    """Bounded recursive formatting, independent of host decimal-int limits."""
    limit = 512
    if isinstance(value, CodeInfo):
        return '<code %s>' % value.co_name
    if isinstance(value, Symbol):
        return value.name
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 256:
        text = hex(value)
        return text[:limit] + '...' if len(text) > limit else text
    if depth >= 25 or id(value) in active:
        return '[...]' if isinstance(value, list) else '{...}' if isinstance(value, (dict, FrozenDict)) else '(...)'
    nested = active | {id(value)}
    render = lambda item: _display(item, depth + 1, nested)
    if isinstance(value, (tuple, list, set, frozenset)):
        values = list(value)
        items = ', '.join(render(item) for item in values[:10])
        if len(values) > 10:
            items += ', ...'
        if isinstance(value, tuple):
            text = '(' + items + (',' if len(values) == 1 else '') + ')'
        elif isinstance(value, list):
            text = '[' + items + ']'
        elif isinstance(value, set):
            text = '{' + items + '}' if values else 'set()'
        else:
            text = 'frozenset({' + items + '})' if values else 'frozenset()'
    elif isinstance(value, (dict, FrozenDict)):
        values = list(value.items())
        items = ', '.join(render(k) + ': ' + render(v) for k, v in values[:10])
        if len(values) > 10:
            items += ', ...'
        text = '{' + items + '}'
        if isinstance(value, FrozenDict):
            text = 'frozendict(' + text + ')'
    elif isinstance(value, SliceInfo):
        text = 'slice(' + ', '.join(render(v) for v in (value.start, value.stop, value.step)) + ')'
    else:
        text = repr(value[:limit]) if isinstance(value, (str, bytes)) and len(value) > limit else repr(value)
    return text[:limit] + '...' if len(text) > limit else text


def _operand(code, profile, opcode, name, arg, offset, width, caches):
    flags, target = {}, None
    if opcode in profile['jrel'] or opcode in profile['jabs']:
        unit = 2 if code.version >= (3, 10) else 1
        if opcode in profile['jabs']:
            target = arg * unit
        else:
            base = offset + width + (2 * caches if code.version >= (3, 12) else 0)
            target = base + (-arg if 'BACKWARD' in name else arg) * unit
        return target, 'to %d' % target, target, flags
    if opcode in profile['const']:
        value = _at(code.co_consts, arg, 'constant', offset)
        return value, _display(value), None, flags
    if opcode in profile['name']:
        index = arg
        if name == 'LOAD_GLOBAL' and code.version >= (3, 11):
            index = arg >> 1
            flags['push_null'] = bool(arg & 1)
        elif name == 'LOAD_ATTR' and code.version >= (3, 12):
            index = arg >> 1
            flags['method'] = bool(arg & 1)
        elif name == 'LOAD_SUPER_ATTR':
            index = arg >> 2
            flags.update(method=bool(arg & 1), two_arg_super=bool(arg & 2))
        value = _at(code.co_names, index, 'name', offset)
        return value, value, None, flags
    if name in ('LOAD_FAST_LOAD_FAST', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW', 'STORE_FAST_STORE_FAST', 'STORE_FAST_LOAD_FAST'):
        locals_ = code.co_localsplusnames if code.version >= (3, 11) else code.co_varnames
        value = tuple(_at(locals_, index, 'local', offset) for index in (arg >> 4, arg & 15))
        return value, ', '.join(value), None, flags
    if opcode in profile['local']:
        locals_ = code.co_localsplusnames if code.version >= (3, 11) else code.co_varnames
        value = _at(locals_, arg, 'local', offset)
        return value, value, None, flags
    if opcode in profile['free']:
        values = code.co_localsplusnames if code.version >= (3, 11) else code.co_cellvars + code.co_freevars
        value = _at(values, arg, 'closure', offset)
        return value, value, None, flags
    if opcode in profile['compare']:
        shift = 5 if code.version >= (3, 13) else 4 if code.version >= (3, 12) else 0
        value = _at(profile['cmp'], arg >> shift, 'comparison', offset)
        if code.version >= (3, 13):
            flags['force_bool'] = bool(arg & 16)
        return value, value, None, flags
    if name == 'LOAD_COMMON_CONSTANT':
        item = _at(profile.get('common', ()), arg, 'common constant', offset)
        value = Symbol(item['symbol']) if 'symbol' in item else item['value']
        return value, _display(value), None, flags
    if name == 'LOAD_SMALL_INT':
        return arg, str(arg), None, flags
    if name == 'LOAD_SPECIAL':
        value = _at(profile.get('special', ()), arg, 'special method', offset)
        return arg, value, None, {'special_method': value}
    if name in ('CALL_INTRINSIC_1', 'CALL_INTRINSIC_2'):
        value = _at(profile.get('intrinsic1' if name.endswith('1') else 'intrinsic2', ()), arg, 'intrinsic', offset)
        return arg, value, None, {'intrinsic': value}
    if name == 'BINARY_OP':
        value = _at(profile.get('binary', ()), arg, 'binary operation', offset)[1]
        return arg, value, None, {'operation': value}
    if name in ('FORMAT_VALUE', 'CONVERT_VALUE'):
        conversion = arg & 3 if name == 'FORMAT_VALUE' else arg
        value = _at((None, Symbol('str'), Symbol('repr'), Symbol('ascii')), conversion, 'conversion', offset)
        if name == 'FORMAT_VALUE':
            spec = bool(arg & 4)
            return (value, spec), _display((value, spec)), None, {'format_spec': spec}
        return value, _display(value), None, flags
    if name == 'EXTENDED_ARG':
        return arg, str(arg), None, flags
    return arg, '', target, flags


def instructions(code, show_caches=False):
    """Decode physical byte offsets, full operands and target-version caches."""
    profile, data, result = _profile(code.version), code.co_code, []
    wordcode = code.version >= (3, 6)
    offset, extended, prefix = 0, 0, None
    limits = getattr(code, '_limits', Limits())
    ranges, range_index = location_ranges(code), 0
    while offset < len(data):
        opcode = data[offset]
        if opcode not in profile['names']:
            raise PycError('unknown opcode %d for Python %d.%d at offset %d' % ((opcode,) + code.version + (offset,)))
        opname = profile['names'][opcode]
        base_op = profile['deopt'].get(opcode, opcode)
        base_name = profile['names'][base_op]
        hasarg = base_op in profile['hasarg']
        width = 2 if wordcode else 3 if hasarg else 1
        if offset + width > len(data):
            raise PycError('truncated instruction at offset %d' % offset)
        arg = None
        if hasarg:
            raw_arg = data[offset + 1] if wordcode else struct.unpack_from('<H', data, offset + 1)[0]
            arg = (extended << (8 if wordcode else 16)) | raw_arg
            if arg > 0xffffffff:
                raise PycError('EXTENDED_ARG operand exceeds 32 bits')
        elif extended:
            raise PycError('EXTENDED_ARG precedes an argument-free opcode')
        caches = profile['caches'].get(base_name, 0)
        size = width + caches * 2
        if offset + size > len(data):
            raise PycError('truncated inline cache at offset %d' % offset)
        while range_index < len(ranges) and ranges[range_index][1] <= offset:
            range_index += 1
        position = ranges[range_index][2] if range_index < len(ranges) and ranges[range_index][0] <= offset else (None,) * 4
        value, rendered, target, flags = (None, '', None, {}) if arg is None else (
            _operand(code, profile, base_op, base_name, arg, offset, width, caches))
        start = offset if prefix is None else prefix
        result.append(Instruction(offset, start, opcode, opname, arg, value, rendered, size,
                                  caches, target, position[0], position, flags=flags))
        if base_op == profile['ext']:
            extended = arg
            prefix = start
        else:
            extended, prefix = 0, None
        if show_caches:
            for index in range(caches):
                at = offset + width + index * 2
                cache = struct.unpack_from('<H', data, at)[0]
                result.append(Instruction(at, at, 0, 'CACHE', None, None, '', 2,
                                          line=position[0], positions=position, flags={'cache_word': cache}))
        offset += size
        if len(result) > limits.max_instructions:
            raise PycError('instruction count limit exceeded')
    if prefix is not None:
        raise PycError('dangling EXTENDED_ARG at end of bytecode')
    targets = {instruction.target for instruction in result if instruction.target is not None}
    for instruction in result:
        instruction.is_jump_target = instruction.offset in targets
    return result


def walk_code(code):
    """Yield stable code IDs and objects; do not recurse forever on references."""
    seen = set()

    def visit(value, path):
        if id(value) in seen:
            return
        if isinstance(value, CodeInfo):
            seen.add(id(value))
            yield path, value
            for index, constant in enumerate(value.co_consts):
                yield from visit(constant, path + '.' + str(index))
        elif isinstance(value, (tuple, list, set, frozenset)):
            seen.add(id(value))
            for index, item in enumerate(value):
                yield from visit(item, path + '.' + str(index))
        elif isinstance(value, (dict, FrozenDict)):
            seen.add(id(value))
            for index, (key, item) in enumerate(value.items()):
                yield from visit(key, path + '.key' + str(index))
                yield from visit(item, path + '.value' + str(index))
        elif isinstance(value, (slice, SliceInfo)):
            seen.add(id(value))
            for field in ('start', 'stop', 'step'):
                yield from visit(getattr(value, field), path + '.' + field)

    yield from visit(code, '0')


def _json_value(value, code_ids, depth=0, seen=None):
    if isinstance(value, CodeInfo):
        return {'type': 'code', 'id': code_ids.get(id(value)), 'name': value.co_name}
    if isinstance(value, Symbol):
        return {'type': value.kind, 'name': value.name}
    if value is Ellipsis:
        return {'type': 'ellipsis'}
    if isinstance(value, bytes):
        return {'type': 'bytes', 'hex': value.hex()}
    if isinstance(value, complex):
        return {'type': 'complex', 'real': _json_value(value.real, code_ids), 'imag': _json_value(value.imag, code_ids)}
    if isinstance(value, float) and not math.isfinite(value):
        return {'type': 'float', 'value': repr(value)}
    if isinstance(value, int) and not isinstance(value, bool) and value.bit_length() > 256:
        return {'type': 'int', 'hex': hex(value)}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if depth >= 100:
        return {'type': 'depth-limit'}
    seen = set() if seen is None else set(seen)
    if id(value) in seen:
        return {'type': 'recursive-reference'}
    seen.add(id(value))
    convert = lambda item: _json_value(item, code_ids, depth + 1, seen)
    if isinstance(value, (tuple, list, set, frozenset)):
        return {'type': type(value).__name__, 'items': [convert(item) for item in value]}
    if isinstance(value, (dict, FrozenDict)):
        return {'type': 'frozendict' if isinstance(value, FrozenDict) else 'dict',
                'items': [[convert(key), convert(item)] for key, item in value.items()]}
    if isinstance(value, (slice, SliceInfo)):
        return {'type': 'slice', 'start': convert(value.start), 'stop': convert(value.stop), 'step': convert(value.step)}
    raise PycError('cannot export value type ' + type(value).__name__)


def to_dict(pyc, show_caches=False):
    codes = list(walk_code(pyc.code))
    ids = {id(code): path for path, code in codes}
    result = {'python_version': pyc.python_version, 'magic': pyc.magic, 'flags': pyc.flags,
              'header_size': pyc.header_size, 'timestamp': pyc.timestamp, 'source_size': pyc.source_size,
              'source_hash': pyc.source_hash.hex() if pyc.source_hash else None, 'code_objects': []}
    for path, code in codes:
        item = {'id': path, 'name': code.co_name, 'qualname': code.co_qualname, 'filename': code.co_filename,
                'argcount': code.co_argcount, 'posonlyargcount': code.co_posonlyargcount,
                'kwonlyargcount': code.co_kwonlyargcount, 'nlocals': code.co_nlocals,
                'stacksize': code.co_stacksize, 'flags': code.co_flags, 'firstlineno': code.co_firstlineno,
                'bytecode_hex': code.co_code.hex(), 'names': list(code.co_names), 'varnames': list(code.co_varnames),
                'cellvars': list(code.co_cellvars), 'freevars': list(code.co_freevars),
                'constants': [_json_value(value, ids) for value in code.co_consts],
                'exception_table': exception_entries(code), 'instructions': []}
        for instruction in instructions(code, show_caches):
            entry = dict(vars(instruction))
            entry['argval'] = _json_value(instruction.argval, ids)
            item['instructions'].append(entry)
        result['code_objects'].append(item)
    return result


def disassemble(pyc, show_caches=False, recursive=True):
    lines = ['CPython %s | magic %d | header %d bytes' % (pyc.python_version, pyc.magic, pyc.header_size)]
    for path, code in walk_code(pyc.code):
        if not recursive and path != '0':
            continue
        lines.extend(('', 'Code %s: %s (%s:%d)' % (path, _display(code.co_qualname), _display(code.co_filename), code.co_firstlineno)))
        for instruction in instructions(code, show_caches):
            argument = '' if instruction.arg is None else str(instruction.arg)
            suffix = ' (%s)' % instruction.argrepr if instruction.argrepr else ''
            lines.append('%5s %s %6d %-34s %s%s' % (
                '' if instruction.line is None else instruction.line,
                '>>' if instruction.is_jump_target else '  ', instruction.offset,
                instruction.opname, argument, suffix))
        table = exception_entries(code)
        if table:
            lines.append('Exception table:')
            for entry in table:
                lines.append('  %(start)d..%(end)d -> %(target)d [%(depth)d] lasti=%(lasti)s' % entry)
    return '\n'.join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', nargs='?')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--json', action='store_true', help='emit code objects and resolved instructions as JSON')
    group.add_argument('--raw', action='store_true', help='extract the main module co_code (hex unless -o is supplied)')
    parser.add_argument('--show-caches', action='store_true')
    parser.add_argument('--no-recursive', action='store_true')
    parser.add_argument('--versions', action='store_true')
    parser.add_argument('--output', '-o')
    args = parser.parse_args(argv)
    if args.versions:
        print('CPython: ' + ', '.join(supported_versions()))
        return 0
    if not args.file:
        parser.error('a .pyc file is required')
    try:
        pyc = load_pyc(args.file)
        if args.raw:
            if args.output:
                Path(args.output).write_bytes(pyc.code.co_code)
            else:
                print(pyc.code.co_code.hex())
        else:
            text = json.dumps(to_dict(pyc, args.show_caches), ensure_ascii=True, indent=2) if args.json else (
                disassemble(pyc, args.show_caches, not args.no_recursive))
            if args.output:
                Path(args.output).write_text(text + '\n', encoding='utf-8')
            else:
                encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
                print(text.encode(encoding, 'backslashreplace').decode(encoding))
        return 0
    except (PycError, OSError) as error:
        print('pyc_to_bytecode: ' + str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
