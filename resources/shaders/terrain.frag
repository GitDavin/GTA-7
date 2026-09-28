#version 330 core
in vec3 vNormal;
in vec2 vUV;
in vec3 vFragPos;
in vec4 vFragPosLightSpace;
out vec4 FragColor;
uniform sampler2D terrainData;
uniform sampler2D roadMask;
uniform sampler2DShadow shadowMap;
uniform float terrainExtent, terrainResolution, seaLevel;
uniform vec3 viewPos, lightDir, sunColor, ambientColor, fogColor;
uniform bool shadowsEnabled;
uniform mat4 lightSpaceMatrix;
uniform float shadowTexelWorld;
float hash(vec2 p) {return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}
float noise(vec2 p) {
    vec2 i=floor(p), f=fract(p); f=f*f*(3.0-2.0*f);
    return mix(mix(hash(i),hash(i+vec2(1,0)),f.x),mix(hash(i+vec2(0,1)),hash(i+vec2(1)),f.x),f.y);
}
void main() {
    vec3 n=normalize(vNormal);
    vec2 uv=((vFragPos.xz/terrainExtent+.5)*(terrainResolution-1.0)+.5)/terrainResolution;
    float road=texture(roadMask,vFragPos.xz/terrainExtent+.5).r;
    // Project the procedural texture on all three planes. World XZ alone
    // stretches into vertical streaks on the steep Sierra rock faces.
    vec3 projection=pow(abs(n),vec3(4.0));
    projection/=max(dot(projection,vec3(1.0)),.0001);
    float broad=dot(projection,vec3(noise(vFragPos.yz*.018),
                                      noise(vFragPos.xz*.018),
                                      noise(vFragPos.xy*.018)));
    float detail=dot(projection,vec3(noise(vFragPos.yz*.22),
                                       noise(vFragPos.xz*.22),
                                       noise(vFragPos.xy*.22)));
    float variation=(broad-.5)*.15+(detail-.5)*.09;
    vec3 grass=vec3(.20,.30,.17)+variation*vec3(.5,.6,.3);
    vec3 scrub=vec3(.32,.34,.23)+variation*vec3(.5,.45,.25);
    vec3 sand=vec3(.67,.60,.41)+variation*.4;
    vec3 rock=vec3(.38,.39,.37)+variation*.55;
    // Slope and elevation split broad grass, sparse scrub and exposed
    // stone. Low-frequency noise breaks the contour into natural patches.
    float slope=1.0-n.y;
    float exposed=smoothstep(.11,.31,slope+(broad-.5)*.11);
    float high=smoothstep(95,235,vFragPos.y);
    float stone=clamp(exposed*(.48+.42*high)+smoothstep(190,315,vFragPos.y)*.31,0,1);
    float dry=smoothstep(55,190,vFragPos.y)*(.35+.3*(1.0-broad));
    vec3 base=mix(mix(grass,scrub,dry),rock,stone);
    float strata=sin(vFragPos.y*.17+broad*5.0)*.018;
    float rockyPatch=smoothstep(.36,.72,broad)*smoothstep(.12,.40,slope);
    base+=stone*(strata+(rockyPatch-.4)*.045);
    base=mix(sand,base,smoothstep(seaLevel+1.2,seaLevel+5.0,vFragPos.y));
    vec3 asphalt=vec3(.092,.100,.108)+noise(vFragPos.xz*.7)*.025;
    vec3 dirt=vec3(.34,.29,.22)+variation*.2;
    vec3 curb=vec3(.52,.51,.46)+variation*.16;
    // The fine mask carries sub-metre shoulder coverage. Derivative-aware
    // thresholds keep bends smooth even when the road spans only a few pixels.
    float aa=max(fwidth(road)*.65,.012);
    float shoulder=smoothstep(.045-aa,.34+aa,road);
    float pavement=smoothstep(.57-aa,.84+aa,road);
    float rural=smoothstep(20,55,vFragPos.y);
    base=mix(base,mix(curb,dirt,rural),shoulder*.93);
    base=mix(base,asphalt,pavement);
    float shadow=0;
    // Same normal-offset lookup as the lit pass, so terrain and the objects
    // standing on it agree about where a shadow starts.
    vec4 ls=lightSpaceMatrix*vec4(vFragPos+n*shadowTexelWorld*(1.2+2.6*clamp(1-dot(n,lightDir),0,1)),1);
    vec3 p=ls.xyz/ls.w*.5+.5;
    if(shadowsEnabled && p.z<1 && p.z>0 && all(greaterThan(p.xy,vec2(0))) && all(lessThan(p.xy,vec2(1)))) {
        vec2 texel=1.0/vec2(textureSize(shadowMap,0));
        float angle=fract(sin(dot(gl_FragCoord.xy,vec2(12.9898,78.233)))*43758.5453)*6.2831853;
        mat2 rot=mat2(cos(angle),-sin(angle),sin(angle),cos(angle));
        float lit=0;
        for(int x=-1;x<=2;++x) for(int y=-1;y<=2;++y)
            lit+=texture(shadowMap,vec3(p.xy+rot*(vec2(x,y)-.5)*texel,p.z-.00045));
        shadow=1-lit/16.0;
    }
    vec3 lit=base*(ambientColor+(1-shadow)*max(dot(n,lightDir),0)*sunColor);
    float fog=smoothstep(600,2700,length(viewPos-vFragPos));
    FragColor=vec4(mix(lit,fogColor,fog),1);
}
