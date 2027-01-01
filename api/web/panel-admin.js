const API_BASE=window.location.origin;
const HEADERS={'X-Emp-Id': localStorage.getItem('lm-emp-id') || localStorage.getItem('empId') || '1','Content-Type':'application/json'};

/* ==========================================
   GLOBAL STATE
   ========================================== */
let DB_ZONAS=[], DB_PEDIDOS=[], DB_CHOFERES=[], DB_VEHICULOS=[], DB_CLIENTES=[], DB_FACTURAS=[], DB_PAGOS=[], DB_USUARIOS=[], DB_SAAS=[];
let pedidosChart,revenueChart,dashboardMap,rutasMap,mrrChart,usageChart,cancelChart;

/* ==========================================
   NAVIGATION
   ========================================== */
document.querySelectorAll('.nav-item[data-section]').forEach(item=>{
  item.addEventListener('click',function(){
    const sec=this.getAttribute('data-section');
    document.querySelectorAll('.section').forEach(s=>s.classList.remove('active'));
    document.querySelectorAll('.nav-item').forEach(n=>n.classList.remove('active'));
    document.getElementById('section-'+sec).classList.add('active');
    this.classList.add('active');
    if(sec==='rutas') setTimeout(initRutasMap,100);
    if(sec==='cuenta') cargarMiCuenta();
    if(sec==='soporte') cargarEstadoServicio();
    if(sec==='facturagen') cargarFacturasGen();
    if(sec==='region') cargarRegion();
  });
});

/* Abre una seccion por su nombre (tambien desde #seccion en la URL: el viejo
   panel-tenant manda aqui sus enlaces). */
/* Alta que no cabe en el plan (402 LIMITE_PLAN): se explica y se ofrece ir
   directo a los planes para subir, en vez de un error suelto. */
function avisoLimitePlan(res){
  if(!res||res.code!=='LIMITE_PLAN')return false;
  const msg=_srv(res.error,'ajs.error_guardar');
  showToast(msg,'warning');
  if(confirm(msg+'\n\n'+_t('ajs.limite_plan_ver_planes')))irASeccion('billing');
  return true;
}

/* Quien tiene la sesion abierta (antes decia siempre "Admin / admin@lastmile.mx"). */
function pintarUsuarioSesion(){
  apiGet('/api/auth/perfil').then(res=>{
    const d=(res&&res.success&&res.data)||{};
    const nombre=d.USU_NOMBRE||d.USU_USUARIO||'';
    const ini=nombre.split(/\s+/).filter(Boolean).slice(0,2).map(x=>x.charAt(0)).join('').toUpperCase();
    const set=(id,v)=>{const e=document.getElementById(id);if(e)e.textContent=v||'';};
    set('ses-nombre',nombre);set('ses-nombre-top',nombre);set('ses-email',d.USU_EMAIL||'');set('ses-iniciales',ini);
  });
}
document.addEventListener('DOMContentLoaded',()=>setTimeout(pintarUsuarioSesion,200));

function irASeccion(sec){
  const nav=document.querySelector('.nav-item[data-section="'+sec+'"]');
  if(nav){nav.click();if(sec==='billing')loadBilling();return true;}
  return false;
}
(function abrirSeccionDelHash(){
  const sec=(window.location.hash||'').replace(/^#/,'');
  if(!sec||sec==='billing'||!/^[a-z-]+$/.test(sec))return;
  const ir=()=>{
    if(sec==='nuevo-pedido'){irASeccion('pedidos');try{abrirNuevoPedido();}catch(e){}return;}
    irASeccion(sec);
  };
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',ir);else setTimeout(ir,0);
})();

/* ==========================================
   MI CUENTA (perfil, contrasena, plan, llaves de API)
   ========================================== */
function cargarMiCuenta(){
  const set=(id,v)=>{const el=document.getElementById(id);if(el)el.value=v||'';};
  const txt=(id,v)=>{const el=document.getElementById(id);if(el)el.textContent=v;};
  apiGet('/api/auth/perfil').then(res=>{
    if(!res||!res.success||!res.data)return;
    const d=res.data;
    set('cta-nombre',d.USU_NOMBRE);set('cta-email',d.USU_EMAIL);set('cta-telefono',d.USU_TELEFONO);set('cta-cargo',d.USU_CARGO);
    txt('cta-usuario',d.USU_USUARIO||'-');
    const roles={admin:_t('tenant.rol_admin'),operacion:_t('tenant.rol_operador'),superadmin:'Superadmin'};
    txt('cta-rol',roles[d.USU_ROL]||d.USU_ROL||'-');
  });
  apiGet('/api/billing/estado').then(res=>{
    if(!res||!res.success||!res.data)return;
    const b=res.data;
    const lim=v=>(v===null||v===undefined)?'∞':window.i18n.formatNumber(v);
    txt('cta-plan-nombre',b.plan_nombre||'-');
    txt('cta-plan-precio',formatCurrency(b.precio_mensual||0)+_t('ui.por_mes'));
    const est={ACTIVA:_t('saas.estado_activo'),TRIAL:_t('ajs.prueba_gratis'),EN_MORA:_t('ajs.pago_pendiente'),
      SUSPENDIDA:_t('ajs.pausada_falta_pago'),CANCELADA:_t('orders.statuses.cancelled')};
    txt('cta-plan-estado',est[b.estado_suscripcion]||_t('ajs.sin_suscripcion'));
    txt('cta-uso-pedidos',window.i18n.formatNumber(b.pedidos_usados||0)+' / '+lim(b.limite_pedidos_mes));
    txt('cta-uso-choferes',window.i18n.formatNumber(b.choferes||0)+' / '+lim(b.limite_choferes));
    txt('cta-uso-usuarios',window.i18n.formatNumber(b.usuarios||0)+' / '+lim(b.limite_usuarios));
  });
  apiGet('/api/billing/pagos').then(res=>{
    const tb=document.getElementById('cta-pagos');if(!tb)return;
    const filas=((res&&res.data)||[]).slice(0,6);
    if(!filas.length){tb.innerHTML='<tr><td colspan="3" style="text-align:center;color:var(--text-muted);padding:14px;">'+_t('admin.sin_pagos_registrados')+'</td></tr>';return;}
    tb.innerHTML=filas.map(p=>'<tr><td>'+escHtml(p.TRP_FECHA_REGISTRO||p.COB_FECHA_COBRO||'-')+'</td><td>'+formatCurrency(p.TRP_MONTO||p.COB_MONTO||0)+
      '</td><td>'+statusBadge(String(p.TRP_ESTATUS||p.COB_ESTATUS||'PENDIENTE').toLowerCase())+'</td></tr>').join('');
  });
  cargarApiKeys();
}

function guardarPerfil(){
  const v=id=>(document.getElementById(id).value||'').trim();
  if(!v('cta-nombre')){showToast(_t('admin.cuenta_nombre_obligatorio'),'error');return;}
  apiPut('/api/auth/perfil',{nombre:v('cta-nombre'),email:v('cta-email'),telefono:v('cta-telefono'),cargo:v('cta-cargo')}).then(res=>{
    if(res&&res.success){showToast(_t('tenant.toast_perfil'),'success');cargarMiCuenta();}
    else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}

function cambiarContrasena(){
  const v=id=>document.getElementById(id).value||'';
  const actual=v('cta-pass-actual'),nueva=v('cta-pass-nueva'),conf=v('cta-pass-confirmar');
  if(!actual||!nueva){showToast(_t('admin.cuenta_pass_requeridas'),'error');return;}
  if(nueva!==conf){showToast(_t('admin.cuenta_pass_no_coinciden'),'error');return;}
  apiPost('/api/auth/change-password',{current_password:actual,new_password:nueva}).then(res=>{
    if(res&&res.success){
      ['cta-pass-actual','cta-pass-nueva','cta-pass-confirmar'].forEach(id=>{document.getElementById(id).value='';});
      showToast(_t('tenant.toast_contrasena'),'success');
      // El servidor cerro todas las sesiones: se vuelve a entrar con la nueva.
      setTimeout(()=>{if(window.LMAuth&&LMAuth.logout)LMAuth.logout();else window.location.href='index.html';},1500);
    }else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}

function cargarApiKeys(){
  apiGet('/api/empresa/api-keys').then(res=>{
    const cont=document.getElementById('cta-keys');if(!cont)return;
    const aviso=document.getElementById('cta-key-plan');
    const btn=document.getElementById('cta-key-generar');
    if(aviso)aviso.style.display=(res&&res.success&&!res.permitida)?'':'none';
    if(btn)btn.disabled=!!(res&&res.success&&!res.permitida);
    const llaves=(res&&res.data)||[];
    if(!llaves.length){cont.innerHTML='<div style="font-size:12px;color:var(--text-muted);padding:6px 0;">'+_t('admin.api_keys_ninguna')+'</div>';return;}
    cont.innerHTML=llaves.map(k=>'<div style="display:flex;align-items:center;gap:8px;padding:8px 0;border-bottom:1px solid var(--border-primary);font-size:12px;">'+
      '<div style="flex:1;min-width:0;"><div style="font-weight:500;">'+escHtml(k.KEY_NOMBRE||'API')+'</div>'+
      '<div style="font-family:monospace;color:var(--text-muted);font-size:11px;">'+escHtml(k.KEY_PREFIJO)+'…</div>'+
      '<div style="color:var(--text-muted);font-size:10px;">'+_t('admin.api_key_ultimo_uso')+' '+escHtml(k.KEY_ULTIMO_USO||_t('admin.api_key_nunca'))+'</div></div>'+
      '<button class="btn btn-ghost btn-sm" style="color:var(--danger,#ef4444);" onclick="revocarApiKey('+Number(k.KEY_ID)+')" title="'+_t('admin.api_key_revocar')+'"><i class="fas fa-trash" style="font-size:10px;"></i></button></div>').join('');
  });
}

function generarApiKey(){
  const nombre=(document.getElementById('cta-key-nombre').value||'').trim();
  apiPost('/api/empresa/api-keys',{nombre:nombre}).then(res=>{
    if(!res||!res.success){showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');cargarApiKeys();return;}
    document.getElementById('cta-key-valor').value=res.data.llave;
    document.getElementById('cta-key-nueva').style.display='';
    document.getElementById('cta-key-nombre').value='';
    showToast(_t('tenant.toast_key_nueva'),'success');
    cargarApiKeys();
  });
}

function copiarApiKey(){
  const el=document.getElementById('cta-key-valor');
  const listo=()=>showToast(_t('tenant.toast_key_copiada'),'success');
  if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(el.value).then(listo,()=>{el.select();document.execCommand('copy');listo();});
  else{el.select();document.execCommand('copy');listo();}
}

function revocarApiKey(id){
  if(!confirm(_t('admin.api_key_confirmar_revocar')))return;
  apiDelete('/api/empresa/api-keys/'+id).then(res=>{
    if(res&&res.success){showToast(_t('tenant.toast_key_revocada'),'success');document.getElementById('cta-key-nueva').style.display='none';cargarApiKeys();}
    else showToast(_srv(res&&res.error,'ajs.error_eliminar'),'error');
  });
}

/* Sidebar toggle */
function toggleSidebar(){
  const sb=document.getElementById('sidebar');
  const mc=document.getElementById('mainContent');
  if(sb){sb.classList.toggle('collapsed');}
  if(mc){mc.classList.toggle('expanded');}
}

/* Pedidos filter */
let pedStatusFilter='';
function filterPedidos(status){
  pedStatusFilter=status;
  const sel=document.getElementById('pedStatusFilter');if(sel)sel.value=status;
  renderPedidos();
}

/* ==========================================
   HELPERS
   ========================================== */
function statusBadge(s){
  const c={pendiente:'badge-warning',transito:'badge-info',en_ruta:'badge-info',asignado:'badge-info',entregado:'badge-success',cancelado:'badge-danger',fallido:'badge-danger',activo:'badge-success',inactivo:'badge-gray',mantenimiento:'badge-warning',timbrada:'badge-success',completado:'badge-success',fallido_pago:'badge-danger',timbrando:'badge-info',borrador:'badge-gray',emitida:'badge-success',anulada:'badge-danger'};
  return '<span class="badge '+(c[s]||'badge-gray')+'">'+escHtml(_estado(s))+'</span>';
}
function planBadge(p){
  const c={Starter:'badge-gray',Pro:'badge-info',Enterprise:'badge-warning',admin:'badge-warning',operacion:'badge-info',chofer:'badge-success',cliente:'badge-gray'};
  const lbl=(c[p]&&/^[a-z]/.test(String(p)))?_estado(p):p;  // roles traducidos; planes son marca
  return '<span class="badge '+(c[p]||'badge-gray')+'">'+escHtml(lbl)+'</span>';
}
function safeColor(c,def){return /^#[0-9a-fA-F]{3,8}$/.test(String(c||''))?c:(def||'#6366f1');}
function parseFecha(v){
  if(!v)return null;
  const t=String(v);
  // Fechas sin zona de la BD (SQLite/columnas TEXT) estan en UTC.
  const d=/^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?(\.\d+)?)?$/.test(t)?new Date(t.replace(' ','T')+(t.length>10?'Z':'T00:00:00')):new Date(t);
  return isNaN(d.getTime())?null:d;
}
function fechaLocalISO(v){const d=parseFecha(v);if(!d)return '';const z=new Date(d.getTime()-d.getTimezoneOffset()*60000);return z.toISOString().slice(0,10);}
function jsArg(v){return escHtml(JSON.stringify(String(v==null?'':v)));}
/* Montos de pedidos y cotizaciones: sin decimales si son cerrados ($130) y con
   sus centavos si los tienen (7,35 €). Antes se redondeaban y 7,35 salia 7. */
function formatCurrency(v){const n=parseFloat(v)||0;return Math.round(n*100)%100===0?window.i18n.formatMoney(n):window.i18n.formatCurrency(n)}
function getTheme(){try{return typeof ThemeManager!=='undefined'?ThemeManager.get():'dark';}catch(e){return 'dark';}}
function openModal(id){const m=document.getElementById(id);if(m)m.classList.add('show')}
function closeModal(id){const m=document.getElementById(id);if(m)m.classList.remove('show')}
function showToast(msg,type){
  const c=document.querySelector('.toast-container');if(!c)return;
  const t=document.createElement('div');t.className='toast toast-'+(type||'info');t.innerHTML='<i class="fas fa-'+(type==='success'?'check-circle':type==='error'?'exclamation-circle':'info-circle')+'"></i> '+escHtml(msg);
  c.appendChild(t);setTimeout(()=>t.remove(),3000);
}

/* ==========================================
   API CALLS
   ========================================== */
function apiGet(path){return fetch(API_BASE+path,{headers:HEADERS}).then(r=>r.json()).catch(e=>({success:false,data:[],error:e.message}))}
function apiPost(path,data){return fetch(API_BASE+path,{method:'POST',headers:HEADERS,body:JSON.stringify(data)}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}
function apiPut(path,data){return fetch(API_BASE+path,{method:'PUT',headers:HEADERS,body:JSON.stringify(data)}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}
function apiDelete(path){return fetch(API_BASE+path,{method:'DELETE',headers:HEADERS}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}

/* ==========================================
   DASHBOARD
   ========================================== */
function deltaTxt(act,ant,sufijo){
  act=Number(act||0);ant=Number(ant||0);
  if(!ant&&!act)return {txt:_t('ajs.sin_movimiento_periodo_anterior'),cls:'var(--text-muted)'};
  if(!ant)return {txt:_t('ajs.nuevo_vs_periodo_anterior'),cls:'var(--success)'};
  const pct=Math.round((act-ant)*100/ant);
  return {txt:(pct>=0?'+':'')+pct+_t('ajs.vs_periodo_anterior')+(sufijo||''),cls:pct>=0?'var(--success)':'var(--danger)'};
}
function setSub(id,txt,color){const e=document.getElementById(id);if(e){e.textContent=txt;e.style.color=color||'var(--text-muted)';}}
/* Datos de muestra del alta: aviso con su conteo y borrado de un clic. */
function cargarDatosMuestra(){
  const ban=document.getElementById('muestra-banner');
  if(!ban)return;
  apiGet('/api/empresa/datos-muestra').then(res=>{
    const d=(res&&res.success&&res.data)||{};
    if(!d.total){ban.style.display='none';return;}
    document.getElementById('muestra-detalle').textContent=_t('admin.muestra_conteo')
      .replace('{clientes}',window.i18n.formatNumber(d.clientes||0))
      .replace('{choferes}',window.i18n.formatNumber(d.choferes||0))
      .replace('{pedidos}',window.i18n.formatNumber(d.pedidos||0));
    ban.style.display='flex';
  });
}
function borrarDatosMuestra(){
  if(!confirm(_t('admin.muestra_confirmar')))return;
  const btn=document.getElementById('muestra-borrar');if(btn)btn.disabled=true;
  apiDelete('/api/empresa/datos-muestra').then(res=>{
    if(btn)btn.disabled=false;
    if(!res||!res.success){showToast(_srv(res&&res.error,'admin.muestra_error'),'error');return;}
    const c=(res.data&&res.data.conservados)||{};
    const kept=(c.clientes||0)+(c.choferes||0)+(c.pedidos||0);
    showToast(kept?_t('admin.muestra_borrados_conservados').replace('{n}',kept):_t('admin.muestra_borrados'),'success');
    cargarDatosMuestra();loadDashboard();
    try{renderPedidos();}catch(e){}try{renderChoferes();}catch(e){}try{renderClientes();}catch(e){}
  });
}
function loadDashboard(){
  cargarDatosMuestra();
  const periodo=(document.getElementById('dash-periodo')||{}).value||'hoy';
  apiGet(`/api/dashboard/${HEADERS['X-Emp-Id']}?periodo=${encodeURIComponent(periodo)}`).then(res=>{
    if(!res.success||!res.data)return;
    const d=res.data;
    const el=id=>document.getElementById(id);
    if(el('kpi-pedidos'))el('kpi-pedidos').textContent=d.PEDIDOS_PERIODO||0;
    if(el('kpi-entregas'))el('kpi-entregas').textContent=d.ENTREGAS_PERIODO||0;
    if(el('kpi-fallidos'))el('kpi-fallidos').textContent=d.FALLIDOS_PERIODO||0;
    if(el('kpi-revenue'))el('kpi-revenue').textContent=formatCurrency(d.INGRESOS_PERIODO||0);
    if(el('kpi-choferes'))el('kpi-choferes').textContent=d.CHOFERES_ACTIVOS||0;
    if(el('kpi-tiempo'))el('kpi-tiempo').textContent=(d.TIEMPO_PROMEDIO_MIN!=null)?Math.round(d.TIEMPO_PROMEDIO_MIN)+'m':'--';
    let x=deltaTxt(d.PEDIDOS_PERIODO,d.PEDIDOS_PERIODO_ANTERIOR);setSub('kpi-pedidos-sub',x.txt,x.cls);
    const intentos=(d.ENTREGAS_PERIODO||0)+(d.FALLIDOS_PERIODO||0);
    setSub('kpi-entregas-sub',intentos?(d.TASA_EXITO_PERIODO+'% exitosa'):_t('ajs.sin_intentos_entrega'),intentos?'var(--success)':'');
    setSub('kpi-fallidos-sub',intentos?_t('ajs.pct_fallo',{pct:window.i18n.formatNumber(Math.round((d.FALLIDOS_PERIODO||0)*1000/intentos)/10)}):_t('ajs.sin_fallos_registrados'),intentos&&d.FALLIDOS_PERIODO?'var(--danger)':'');
    x=deltaTxt(d.INGRESOS_PERIODO,d.INGRESOS_PERIODO_ANTERIOR);setSub('kpi-revenue-sub',x.txt,x.cls);
    setSub('kpi-choferes-sub',_t('ajs.de_n_registrados',{n:d.CHOFERES_TOTAL||0}),'var(--text-secondary)');
    if(d.TIEMPO_PROMEDIO_MIN!=null&&d.TIEMPO_PROMEDIO_MIN_ANTERIOR!=null){
      const diff=Math.round(d.TIEMPO_PROMEDIO_MIN-d.TIEMPO_PROMEDIO_MIN_ANTERIOR);
      setSub('kpi-tiempo-sub',(diff>0?'+':'')+diff+' '+_t('ajs.min_vs_periodo_anterior')+'',diff<=0?'var(--success)':'var(--danger)');
    }else setSub('kpi-tiempo-sub',d.TIEMPO_PROMEDIO_MIN!=null?_t('ajs.recoleccion_entrega'):_t('ajs.sin_entregas_tiempo_registrado'));
  }).catch(()=>{});

  // Contadores de la seccion Pedidos
  apiGet('/api/pedidos').then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    const el=id=>document.getElementById(id);
    const st=p=>(p.PED_ESTADO||'').toUpperCase();
    if(el('ped-total'))el('ped-total').textContent=DB_PEDIDOS.length;
    if(el('ped-pendiente'))el('ped-pendiente').textContent=DB_PEDIDOS.filter(p=>st(p)==='PENDIENTE').length;
    if(el('ped-transito'))el('ped-transito').textContent=DB_PEDIDOS.filter(p=>st(p)==='EN_RUTA').length;
    if(el('ped-entregado'))el('ped-entregado').textContent=DB_PEDIDOS.filter(p=>st(p)==='ENTREGADO').length;
  }).catch(()=>{});
}

/* ==========================================
   PEDIDOS
   ========================================== */
function renderPedidos(){
  const sucF=(document.getElementById('pedSucursalFilter')||{}).value||'';
  apiGet('/api/pedidos?limite=500'+(sucF?'&sucursal='+encodeURIComponent(sucF):'')).then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    const st=p=>(p.PED_ESTADO||'').toUpperCase();
    const cnt=id=>document.getElementById(id);
    if(cnt('ped-total'))cnt('ped-total').textContent=DB_PEDIDOS.length;
    if(cnt('ped-pendiente'))cnt('ped-pendiente').textContent=DB_PEDIDOS.filter(p=>st(p)==='PENDIENTE').length;
    if(cnt('ped-transito'))cnt('ped-transito').textContent=DB_PEDIDOS.filter(p=>st(p)==='EN_RUTA').length;
    if(cnt('ped-entregado'))cnt('ped-entregado').textContent=DB_PEDIDOS.filter(p=>st(p)==='ENTREGADO').length;
    if(cnt('ped-cancelado'))cnt('ped-cancelado').textContent=DB_PEDIDOS.filter(p=>st(p)==='CANCELADO').length;
    const q=((document.getElementById('pedSearch')||{}).value||'').toLowerCase().trim();
    const cli=(document.getElementById('pedClienteFilter')||{}).value||'';
    const fecha=(document.getElementById('pedDateFilter')||{}).value||'';
    let filtered=DB_PEDIDOS.filter(p=>st(p)!=='ELIMINADO');
    if(pedStatusFilter)filtered=filtered.filter(p=>st(p)===pedStatusFilter.toUpperCase());
    if(cli)filtered=filtered.filter(p=>String(p.CLI_ID||'')===cli);
    if(fecha)filtered=filtered.filter(p=>fechaLocalISO(p.PED_FECHA_PEDIDO)===fecha);
    if(q)filtered=filtered.filter(p=>[p.PED_NUMERO,p.PED_CLIENTE_NOMBRE,p.PED_DESTINO_DIR,p.PED_DESTINO_COL,p.CHOFER_ASIGNADO].some(v=>String(v||'').toLowerCase().includes(q)));
    const countEl=document.getElementById('pedidosCount');
    if(countEl)countEl.textContent=_t('ajs.n_registros',{n:filtered.length});
    const tbody=document.getElementById('pedidosTableBody');
    if(!tbody)return;
    if(!filtered.length){tbody.innerHTML='<tr><td colspan="8" style="text-align:center;padding:24px;color:var(--text-muted);font-size:12px;">'+_t('ajs.no_hay_pedidos_estos_filtros')+'</td></tr>';return;}
    tbody.innerHTML=filtered.slice(0,100).map(p=>{
      const id=Number(p.PED_ID||p.id);
      const folio=escHtml(p.PED_NUMERO||'PED-'+id);
      const cliente=escHtml(p.PED_CLIENTE_NOMBRE||'-');
      const destino=escHtml(p.PED_DESTINO_DIR||'-');
      const chofer=escHtml(p.CHOFER_ASIGNADO||'-');
      const estado=(p.PED_ESTADO||'pendiente').toLowerCase();
      const fd=parseFecha(p.PED_FECHA_PEDIDO);const fecha=fd?_fmtDate(fd):'-';
      const total=p.PED_COSTO_TOTAL||0;
      const cancelable=['ENTREGADO','CANCELADO','ELIMINADO'].indexOf(st(p))===-1;
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+folio+'</td>'+
        '<td>'+cliente+'</td>'+
        '<td style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">'+destino+'</td>'+
        '<td>'+chofer+'</td>'+
        '<td>'+statusBadge(estado)+'</td>'+
        '<td>'+fecha+'</td>'+
        '<td style="font-weight:500;">'+formatCurrency(total)+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="verPedido('+id+')" title="'+_t('common.view')+'"><i class="fas fa-eye" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="generarTrackingLink('+id+')" title="'+_t('ajs.link_seguimiento_cliente')+'"><i class="fas fa-link" style="font-size:10px;"></i></button>'+
          (cancelable?'<button class="btn btn-ghost btn-sm" onclick="abrirCancelarPedido('+id+')" title="'+_t('common.cancel')+'" style="color:var(--warning);"><i class="fas fa-ban" style="font-size:10px;"></i></button>':'')+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarPedido('+id+')" title="'+_t('common.delete')+'" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast(_t('ajs.error_cargando_pedidos'),'error'));
}

function verPedido(id){
  const p=DB_PEDIDOS.find(x=>(x.PED_ID||x.id)==id);
  if(!p)return;
  const el=document.getElementById('pedidoDetalleContent');
  if(!el)return;
  el.innerHTML=
    '<div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;">'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('orders.folio')+'</label><div style="font-size:14px;font-weight:600;color:var(--accent);">'+escHtml(p.PED_NUMERO||'PED-'+p.PED_ID)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('common.status')+'</label><div>'+statusBadge((p.PED_ESTADO||'pendiente').toLowerCase())+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('common.client')+'</label><div style="font-size:14px;">'+escHtml(p.PED_CLIENTE_NOMBRE||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('common.phone')+'</label><div style="font-size:14px;">'+escHtml(p.PED_CLIENTE_TELEFONO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('admin.origen')+'</label><div style="font-size:14px;">'+escHtml(p.PED_ORIGEN_DIR||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('saas.col_destino')+'</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_DIR||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('ajs.colonia_destino')+'</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_COL||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('ajs.cp_destino')+'</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_CP||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('register.city')+'</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_CIUDAD||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('ajs.estado_destino')+'</label><div style="font-size:14px;">'+escHtml(p.PED_DESTINO_ESTADO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('common.driver')+'</label><div style="font-size:14px;">'+escHtml(p.CHOFER_ASIGNADO||_t('tenant.sin_asignar'))+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('common.vehicle')+'</label><div style="font-size:14px;">'+escHtml(p.UNIDAD_ASIGNADA||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('chofer.bultos')+'</label><div style="font-size:14px;">'+escHtml(p.PED_BULTOS||1)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">Peso (kg)</label><div style="font-size:14px;">'+escHtml(p.PED_PESO_KG||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('ajs.costo_envio')+'</label><div style="font-size:14px;font-weight:600;">'+formatCurrency(p.PED_COSTO_ENVIO||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('ajs.costo_total')+'</label><div style="font-size:14px;font-weight:600;">'+formatCurrency(p.PED_COSTO_TOTAL||0)+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('admin.forma_pago')+'</label><div style="font-size:14px;">'+escHtml(p.PED_FORMA_PAGO||'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('common.priority')+'</label><div style="font-size:14px;">'+escHtml(p.PED_PRIORIDAD||'NORMAL')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('tracking.order_date')+'</label><div style="font-size:14px;">'+(p.PED_FECHA_PEDIDO?_fmtDateTime(p.PED_FECHA_PEDIDO):'-')+'</div></div>'+
    '<div><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('billing.reference')+'</label><div style="font-size:14px;">'+escHtml(p.PED_REFERENCIA||'-')+'</div></div>'+
    '<div style="grid-column:span 2;"><label style="font-size:11px;color:var(--text-muted);text-transform:uppercase;">'+_t('tenant.th_descripcion')+'</label><div style="font-size:14px;">'+escHtml(p.PED_DESCRIPCION||p.PED_INSTRUCCIONES||_t('ajs.sin_descripcion'))+'</div></div>'+
    '<div style="grid-column:span 2;display:flex;gap:8px;margin-top:8px;"><button class="btn btn-ghost btn-sm" onclick="generarTrackingLink('+Number(p.PED_ID)+')"><i class="fas fa-link"></i> '+_t('ajs.link_seguimiento')+'</button></div>'+
    '</div>';
  openModal('modalDetallePedido');
}

function eliminarPedido(id){
  if(!confirm(_t('ajs.eliminar_pedido')+id+'?'))return;
  apiDelete('/api/pedidos/'+id).then(res=>{
    if(res.success){showToast(_t('ajs.pedido_eliminado'),'success');renderPedidos();}
    else showToast(_srv(res.error,'ajs.error_eliminar'),'error');
  });
}

/* ==========================================
   CHOFERES
   ========================================== */
function renderChoferes(){
  apiGet('/api/choferes').then(res=>{
    if(!res.data)return;
    DB_CHOFERES=res.data;
    const tbody=document.getElementById('choferesTableBody');
    if(!tbody)return;
    const activos=DB_CHOFERES.filter(c=>(c.CHO_ESTATUS||c.CHO_ESTADO||c.estado||'ACTIVO')==='ACTIVO').length;
    const inactivos=DB_CHOFERES.length-activos;
    const el=id=>document.getElementById(id);
    if(el('ch-activos'))el('ch-activos').textContent=activos;
    if(el('ch-inactivos'))el('ch-inactivos').textContent=inactivos;

    tbody.innerHTML=DB_CHOFERES.map(c=>{
      const id=c.CHO_ID||c.CHF_ID||c.id;
      const nombre=(c.CHO_NOMBRE||c.CHF_NOMBRE||c.nombre||'');
      const apellido=c.CHO_APELLIDO||c.CHF_APELLIDO||c.apellido||'';
      const full=(nombre+' '+apellido).trim()||'-';
      const tel=c.CHO_TELEFONO||c.CHF_TELEFONO||c.telefono||'-';
      const vehObj=DB_VEHICULOS.find(v=>String(v.VEH_ID)===String(c.CHO_VEH_ID||''));
      const veh=vehObj?((vehObj.VEH_UNIDAD||vehObj.VEH_PLACAS||'')+(vehObj.VEH_PLACAS&&vehObj.VEH_UNIDAD!==vehObj.VEH_PLACAS?' ('+vehObj.VEH_PLACAS+')':'')):'-';
      const estado=(c.CHO_ESTATUS||c.CHF_ESTADO||c.estado||'ACTIVO');
      const vinculado=!!c.CHO_USU_ID;
      return '<tr>'+
        '<td style="font-weight:500;">'+escHtml(full)+(vinculado?' <i class="fas fa-user-check" title="'+_t('ajs.cuenta_acceso')+'" style="font-size:10px;color:var(--success);"></i>':'')+'</td>'+
        '<td>'+escHtml(tel)+'</td>'+
        '<td>'+escHtml(veh)+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarChofer('+Number(id)+')" title="'+_t('common.edit')+'"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="abrirRecorrido('+Number(id)+','+jsArg(full)+')" title="'+_t('admin.recorrido_titulo')+'"><i class="fas fa-route" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="abrirLinkUsuario('+Number(id)+')" title="'+(vinculado?_t('ajs.cambiar_cuenta_acceso'):_t('ajs.vincular_cuenta_acceso'))+'"><i class="fas fa-link" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarChofer('+Number(id)+','+jsArg(full)+')" title="'+_t('common.delete')+'" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast(_t('ajs.error_cargando_choferes'),'error'));
}

function editarChofer(id){
  const c=DB_CHOFERES.find(x=>(x.CHO_ID||x.CHF_ID||x.id)==id);
  if(!c)return showToast(_t('ajs.chofer_no_encontrado'),'error');
  const modal=document.getElementById('modalNuevoChofer');
  if(!modal)return showToast(_t('ajs.modal_no_encontrado'),'error');
  const inputs=modal.querySelectorAll('input,select');
  llenarSelectVehiculos(c.CHO_VEH_ID);
  inputs[0].value=c.CHO_NOMBRE||'';
  inputs[1].value=c.CHO_TELEFONO||'';
  inputs[2].value=c.CHO_LICENCIA||'';
  inputs[4].value=c.CHO_EMAIL||'';
  inputs[5].value=(c.CHO_ESTATUS||'ACTIVO')==='ACTIVO'?'ACTIVO':'INACTIVO';
  const rfcEl=document.getElementById('choRfc');
  if(rfcEl)rfcEl.value=c.CHO_RFC||'';
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent=_t('ajs.editar_chofer');
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('common.refresh')+'';
  openModal('modalNuevoChofer');
}

function saveChofer(){
  const modal=document.getElementById('modalNuevoChofer');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const nombre=inputs[0].value.trim();
  const telefono=inputs[1].value.trim();
  const licencia=inputs[2].value.trim();
  const email=inputs[4].value.trim();
  // El select manda el codigo (antes el texto traducido: en otro idioma todo chofer nacia INACTIVO).
  const estatus=inputs[5].value==='INACTIVO'?'INACTIVO':'ACTIVO';
  if(!nombre){showToast(_t('ajs.nombre_requerido'),'error');return;}
  const vehSel=document.getElementById('cho-vehiculo');
  const rfcEl=document.getElementById('choRfc');
  const data={nombre:nombre,telefono:telefono,licencia:licencia,email:email,estatus:estatus,
              rfc:rfcEl?rfcEl.value.trim().toUpperCase():'',veh_id:vehSel?(vehSel.value||null):null};
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  // La sucursal va en el cuerpo del alta (antes se agregaba despues de enviar y se perdia).
  const sucSel=document.getElementById('cho-sucursal');
  if(sucSel&&!isEdit)data.sucId=sucSel.value?Number(sucSel.value):null;
  const promise=isEdit?apiPut('/api/choferes/'+editingId,data):apiPost('/api/choferes',data);
  promise.then(res=>{
    if(res.success){
      // Al editar, la sucursal se asigna aparte (multi-sucursal).
      if(isEdit&&sucSel&&(DB_SUCURSALES||[]).length)apiPost('/api/sucursales/asignar',{cho_id:Number(editingId),suc_id:sucSel.value||null});
      showToast(isEdit?_t('ajs.chofer_actualizado'):_t('ajs.chofer_creado'),'success');closeModal('modalNuevoChofer');modal.removeAttribute('data-editing');renderChoferes();}
    else if(!avisoLimitePlan(res))showToast(_srv(res.error,'ajs.error_guardar'),'error');
  });
}
function llenarSelectVehiculos(sel){
  const s=document.getElementById('cho-vehiculo');if(!s)return;
  s.innerHTML='<option value="">'+_t('tenant.sin_asignar')+'</option>'+DB_VEHICULOS.map(v=>'<option value="'+Number(v.VEH_ID)+'">'+escHtml((v.VEH_UNIDAD||'')+' '+(v.VEH_PLACAS&&v.VEH_PLACAS!==v.VEH_UNIDAD?v.VEH_PLACAS:'')+' '+(v.VEH_TIPO||''))+'</option>').join('');
  s.value=sel?String(sel):'';
}
function eliminarChofer(id,nombre){
  if(!confirm(_t('ajs.eliminar_chofer')+nombre+'"'))return;
  apiDelete('/api/choferes/'+id).then(res=>{
    if(res.success){showToast(_t('ajs.chofer_eliminado'),'success');renderChoferes();}
    else showToast(_srv(res.error,'ajs.error_eliminar'),'error');
  });
}

/* ==========================================
   VEHICULOS
   ========================================== */
function renderVehiculos(){
  cargarMantenimiento();
  apiGet('/api/vehiculos').then(res=>{
    if(!res.data)return;
    DB_VEHICULOS=res.data;
    const tbody=document.getElementById('vehiculosTableBody');
    if(!tbody)return;

    tbody.innerHTML=DB_VEHICULOS.map(v=>{
      const id=v.VEH_ID||v.id;
      const unidad=v.VEH_UNIDAD||'-';
      const placa=v.VEH_PLACAS||v.VEH_PLACA||'-';
      const tipo=v.VEH_TIPO||v.tipo||'-';
      const marca=v.VEH_MARCA||v.marca||'-';
      const modelo=v.VEH_MODELO||v.modelo||'-';
      const chofer=v.CHOFER_NOMBRE||v.chofer||'-';
      const km=v.VEH_KM||v.km||0;
      const estado=(v.VEH_ESTATUS||v.VEH_ESTADO||v.estado||'DISPONIBLE');
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+escHtml(unidad)+'</td>'+
        '<td>'+escHtml(placa)+'</td>'+
        '<td>'+escHtml(tipoVehiculo(tipo))+'</td>'+
        '<td>'+escHtml(marca+' '+modelo)+'</td>'+
        '<td>'+escHtml(window.i18n.formatDistance(km,0))+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarVehiculo('+Number(id)+')" title="'+_t('common.edit')+'"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
    if(DB_CHOFERES.some(c=>c.CHO_VEH_ID))renderChoferes();
  }).catch(()=>showToast(_t('ajs.error_cargando_vehiculos'),'error'));
}

/* ==========================================
   CARTA PORTE 3.1 (CFDI de Traslado)
   La necesita quien traslada mercancia por carretera FEDERAL; el reparto
   dentro de la ciudad no (regla 2.7.7.2.1 de la RMF).
   ========================================== */
let CP_CATALOGOS=null;
let CP_PEDIDOS=[];

/* CFDI, Carta Porte y sus catalogos del SAT solo existen para empresas de Mexico
   (el servidor responde 409 SOLO_MEXICO): fuera ni se piden. */
function soloMexico(fn){
  const listo=(window.i18n&&window.i18n.ready)?window.i18n.ready():Promise.resolve();
  return Promise.resolve(listo).then(()=>{if(window.i18n.esMexico())return fn();});
}
function cargarCatalogosCP(){
  if(!window.i18n.esMexico())return Promise.resolve(null);
  if(CP_CATALOGOS)return Promise.resolve(CP_CATALOGOS);
  return apiGet('/api/cfdi/carta-porte/catalogos').then(res=>{
    CP_CATALOGOS=(res&&res.data)||null;
    return CP_CATALOGOS;
  }).catch(()=>null);
}

function llenarSelectCP(id,mapa,vacio){
  const sel=document.getElementById(id);
  if(!sel||!mapa)return;
  const actual=sel.value;
  sel.innerHTML='<option value="">'+escHtml(vacio||_t('ajs.sin_especificar'))+'</option>'+
    Object.keys(mapa).map(k=>'<option value="'+escHtml(k)+'">'+escHtml(k+' - '+mapa[k])+'</option>').join('');
  if(actual)sel.value=actual;
}

function camposCPVehiculo(){
  const val=id=>{const el=document.getElementById(id);return el?String(el.value).trim():'';};
  return {configSat:val('vehConfigSat'),permisoSct:val('vehPermisoSct'),numPermisoSct:val('vehNumPermiso'),
          aseguradora:val('vehAseguradora'),poliza:val('vehPoliza'),pesoBrutoT:val('vehPesoBruto')};
}

function pintarCPVehiculo(v){
  cargarCatalogosCP().then(cat=>{
    if(cat){llenarSelectCP('vehConfigSat',cat.config_vehicular);llenarSelectCP('vehPermisoSct',cat.permisos_sct);}
    const set=(id,valor)=>{const el=document.getElementById(id);if(el)el.value=valor==null?'':valor;};
    set('vehConfigSat',(v||{}).VEH_CONFIG_SAT);set('vehPermisoSct',(v||{}).VEH_PERMISO_SCT);
    set('vehNumPermiso',(v||{}).VEH_NUM_PERMISO_SCT);set('vehAseguradora',(v||{}).VEH_ASEGURADORA);
    set('vehPoliza',(v||{}).VEH_POLIZA);set('vehPesoBruto',(v||{}).VEH_PESO_BRUTO_T);
  });
}

function abrirCartaPorte(){
  cargarCatalogosCP();
  const pon=(id,html)=>{const el=document.getElementById(id);if(el)el.innerHTML=html;};
  pon('cp-preview','');
  const sel=document.getElementById('cpDistancia');
  if(sel)sel.value='';
  Promise.all([apiGet('/api/cfdi/carta-porte/pedidos'),apiGet('/api/vehiculos'),apiGet('/api/choferes')])
    .then(([peds,vehs,chos])=>{
      CP_PEDIDOS=(peds&&peds.data)||[];
      pon('cpPedido',CP_PEDIDOS.length
        ?'<option value="">'+_t('ajs.selecciona_pedido')+'</option>'+CP_PEDIDOS.map(p=>'<option value="'+Number(p.PED_ID)+'">'+
            escHtml((p.PED_NUMERO||('#'+p.PED_ID))+' - '+(p.PED_CLIENTE_NOMBRE||'')+' - '+(p.PED_DESTINO_DIR||''))+'</option>').join('')
        :'<option value="">'+_t('ajs.no_hay_pedidos_sin_carta')+'</option>');
      pon('cpVehiculo','<option value="">'+_t('ajs.selecciona_vehiculo')+'</option>'+((vehs&&vehs.data)||[]).map(v=>
        '<option value="'+Number(v.VEH_ID)+'">'+escHtml((v.VEH_UNIDAD||'')+' '+(v.VEH_PLACAS||''))+'</option>').join(''));
      pon('cpChofer','<option value="">'+_t('ajs.selecciona_chofer')+'</option>'+((chos&&chos.data)||[]).map(c=>
        '<option value="'+Number(c.CHO_ID)+'">'+escHtml(((c.CHO_NOMBRE||'')+' '+(c.CHO_APELLIDO||'')).trim())+'</option>').join(''));
      openModal('modalCartaPorte');
    }).catch(()=>showToast(_t('ajs.no_se_pudo_cargar_informacion'),'error'));
}

function datosCartaPorte(){
  const val=id=>{const el=document.getElementById(id);return el?String(el.value).trim():'';};
  const d={pedId:parseInt(val('cpPedido'),10)||0};
  if(val('cpVehiculo'))d.vehId=parseInt(val('cpVehiculo'),10);
  if(val('cpChofer'))d.choId=parseInt(val('cpChofer'),10);
  if(val('cpDistancia'))d.distanciaKm=parseFloat(val('cpDistancia'));
  return d;
}

function previewCartaPorte(){
  const out=document.getElementById('cp-preview');
  const d=datosCartaPorte();
  if(!out)return;
  if(!d.pedId){out.innerHTML='';return;}
  // Si falta un dato del SAT se dice AQUI, antes de gastar folio y antes del PAC.
  apiPost('/api/cfdi/carta-porte/preview',d).then(res=>{
    if(!res.success){
      out.innerHTML='<div style="padding:10px 12px;border-left:3px solid var(--danger);background:var(--bg-card-hover);border-radius:6px;">'+
        escHtml(_srv(res.error,'ajs.faltan_datos'))+'</div>';
      return;
    }
    const c=res.carta_porte||{};
    const fila=(k,v)=>'<div style="display:flex;justify-content:space-between;padding:3px 0;"><span style="color:var(--text-muted);">'+
      escHtml(k)+'</span><strong>'+escHtml(v==null?'':String(v))+'</strong></div>';
    out.innerHTML='<div style="padding:12px;border-left:3px solid var(--success);background:var(--bg-card-hover);border-radius:6px;">'+
      '<div style="font-weight:600;margin-bottom:6px;">'+_t('ajs.listo_timbrar')+'</div>'+
      fila(_t('ajs.folio_complemento_idccp'),c.idccp)+fila(_t('ajs.distancia'),(c.distancia_km||0)+' km')+
      fila(_t('operacion.peso'),(c.peso_kg||0)+' kg')+fila(_t('ajs.cp_cp'),(c.origen_cp||'')+' -> '+(c.destino_cp||''))+
      fila(_t('drivers.plate'),c.placa)+fila(_t('cp.permiso'),c.permiso)+fila(_t('tenant.rol_operador'),c.operador)+'</div>';
  });
}

function emitirCartaPorte(timbrar){
  const d=datosCartaPorte();
  if(!d.pedId){showToast(_t('ajs.elige_pedido_se_traslada'),'error');return;}
  d.timbrar=!!timbrar;
  apiPost('/api/cfdi/carta-porte',d).then(res=>{
    if(res.success){
      showToast(escHtml(_srv(res.message, 'ajs.carta_porte_emitida')),'success');
      closeModal('modalCartaPorte');
      renderCFDI();renderCartaPorte();
    }else{
      showToast(escHtml(_srv(res.error,'ajs.no_se_pudo_emitir')),'error');
      previewCartaPorte();
    }
  });
}

function renderCartaPorte(){
  const el=document.getElementById('cp-lista');
  if(!el)return;
  apiGet('/api/cfdi/facturas').then(res=>{
    const cps=((res&&res.data)||[]).filter(f=>f.FAC_CARTA_PORTE==='S');
    if(!cps.length){el.textContent=_t('ajs.todavia_no_has_emitido_ninguna');return;}
    el.innerHTML=cps.slice(0,5).map(f=>'<div style="display:flex;justify-content:space-between;padding:4px 0;border-bottom:1px solid var(--border-primary);">'+
      '<span><strong>'+escHtml((f.FAC_SERIE||'')+'-'+(f.FAC_FOLIO||''))+'</strong> '+escHtml(f.FAC_IDCCP||'')+'</span>'+
      '<span>'+escHtml(f.FAC_ESTATUS||'')+'</span></div>').join('');
  }).catch(()=>{});
}

function nuevoVehiculo(){
  const modal=document.getElementById('modalNuevoVehiculo');
  if(!modal)return;
  modal.removeAttribute('data-editing');
  const inputs=modal.querySelectorAll('input,select');
  for(let i=0;i<6;i++){if(inputs[i]&&inputs[i].tagName==='INPUT')inputs[i].value='';}
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent=_t('drivers.newVehicle');
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('admin.crear')+'';
  pintarCPVehiculo(null);
  openModal('modalNuevoVehiculo');
}

function editarVehiculo(id){
  const v=DB_VEHICULOS.find(x=>(x.VEH_ID||x.id)==id);
  if(!v)return showToast(_t('ajs.vehiculo_no_encontrado'),'error');
  const modal=document.getElementById('modalNuevoVehiculo');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  inputs[0].value=v.VEH_PLACAS||v.VEH_PLACA||'';
  inputs[1].value=v.VEH_TIPO||'CAMIONETA';
  inputs[2].value=v.VEH_MARCA||'';
  inputs[3].value=v.VEH_MODELO||'';
  inputs[4].value=v.VEH_ANIO||'';
  inputs[5].value=['MANTENIMIENTO','INACTIVO'].includes(v.VEH_ESTATUS)?v.VEH_ESTATUS:'DISPONIBLE';
  pintarCPVehiculo(v);
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent=_t('ajs.editar_vehiculo');
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('common.refresh')+'';
  openModal('modalNuevoVehiculo');
}

/* Tipo de vehiculo en el idioma de la pantalla (se guarda el codigo). */
function tipoVehiculo(t){
  const k={MOTOCICLETA:'admin.motocicleta',MOTO:'admin.motocicleta',VAN:'admin.van',CAMIONETA:'admin.camioneta',AUTO:'admin.auto'}[String(t||'').toUpperCase()];
  return k?_t(k):(t||'-');
}

function saveVehiculo(){
  const modal=document.getElementById('modalNuevoVehiculo');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const placas=inputs[0].value.trim();
  const tipo=inputs[1].value;
  const marca=inputs[2].value.trim();
  const modelo=inputs[3].value.trim();
  const anio=inputs[4].value.trim();
  const estatus=inputs[5].value||'DISPONIBLE';
  if(!placas){showToast(_t('ajs.placas_requeridas'),'error');return;}
  const data=Object.assign({unidad:placas,placas:placas,tipo:tipo,marca:marca,modelo:modelo,anio:anio,estatus:estatus},
                           camposCPVehiculo());
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const promise=isEdit?apiPut('/api/vehiculos/'+editingId,data):apiPost('/api/vehiculos',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?_t('ajs.vehiculo_actualizado'):_t('ajs.vehiculo_creado'),'success');closeModal('modalNuevoVehiculo');modal.removeAttribute('data-editing');renderVehiculos();}
    else showToast(_srv(res.error,'ajs.error_guardar'),'error');
  });
}

/* ==========================================
   CLIENTES
   ========================================== */
function renderClientes(){
  apiGet('/api/clientes').then(res=>{
    if(!res.data)return;
    DB_CLIENTES=res.data;
    const tbody=document.getElementById('clientesTableBody');
    if(!tbody)return;

    tbody.innerHTML=DB_CLIENTES.map(c=>{
      const id=c.CLI_ID||c.id;
      const nombre=escHtml(c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||c.nombre||c.empresa||'-');
      const contacto=escHtml(c.CLI_CONTACTO||c.contacto||'-');
      const email=escHtml(c.CLI_EMAIL||c.email||'-');
      const tel=escHtml(c.CLI_TELEFONO||c.telefono||'-');
      const estado=(c.CLI_ESTATUS||c.CLI_ESTADO||c.estado||'ACTIVO');
      return '<tr>'+
        '<td style="font-weight:500;">'+nombre+'</td>'+
        '<td>'+contacto+'</td>'+
        '<td>'+email+'</td>'+
        '<td>'+tel+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarCliente('+Number(id)+')" title="'+_t('common.edit')+'"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarCliente('+Number(id)+','+jsArg(c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||'')+')" title="'+_t('common.delete')+'" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast(_t('ajs.error_cargando_clientes'),'error'));
}

function editarCliente(id){
  const c=DB_CLIENTES.find(x=>(x.CLI_ID||x.id)==id);
  if(!c)return showToast(_t('ajs.cliente_no_encontrado'),'error');
  const modal=document.getElementById('modalNuevoCliente');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  inputs[0].value=c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||'';
  inputs[1].value=c.CLI_RFC||'';
  inputs[2].value=c.CLI_CONTACTO||'';
  inputs[3].value=c.CLI_EMAIL||'';
  inputs[4].value=c.CLI_TELEFONO||'';
  inputs[5].value=c.CLI_TIPO_CLIENTE||'GENERAL';
  const set=(id,v)=>{const el=document.getElementById(id);if(el)el.value=v||'';};
  set('cliCp',c.CLI_CP);
  set('cliRegimen',c.CLI_REGIMEN_FISCAL);
  set('cliUsoCfdi',c.CLI_USO_CFDI);
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent=_t('ajs.editar_cliente');
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('common.refresh')+'';
  openModal('modalNuevoCliente');
}

function saveCliente(){
  const modal=document.getElementById('modalNuevoCliente');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const razon=inputs[0].value.trim();
  const rfc=inputs[1].value.trim();
  const contacto=inputs[2].value.trim();
  const email=inputs[3].value.trim();
  const telefono=inputs[4].value.trim();
  if(!razon){showToast(_t('ajs.razon_social_requerida'),'error');return;}
  const val=id=>{const el=document.getElementById(id);return el?el.value.trim():'';};
  const cp=val('cliCp');
  // CP de 5 digitos, RFC con regimen y uso de CFDI: reglas del SAT, solo en Mexico.
  // Fuera (NL "1012 JS", BR "01310-100", JP "100-0005"...) el CP y el numero fiscal son libres.
  const mx=window.i18n.esMexico();
  if(mx&&cp&&!/^[0-9]{5}$/.test(cp)){showToast(_t('ajs.codigo_postal_son_5_digitos'),'error');return;}
  // Con RFC pero sin regimen ni CP, el SAT rechaza su factura al timbrarla.
  if(mx&&rfc&&!['XAXX010101000','XAXX010101010'].includes(rfc.toUpperCase())&&(!val('cliRegimen')||!cp)){
    showToast(_t('ajs.facturarle_necesitas_regimen_fiscal_codi'),'error');return;}
  const data={razon_social:razon,rfc:rfc,contacto:contacto,email:email,telefono:telefono,
    cp:cp,regimen_fiscal:val('cliRegimen'),uso_cfdi:val('cliUsoCfdi')};
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const promise=isEdit?apiPut('/api/clientes/'+editingId,data):apiPost('/api/clientes',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?_t('ajs.cliente_actualizado'):_t('ajs.cliente_creado'),'success');closeModal('modalNuevoCliente');modal.removeAttribute('data-editing');renderClientes();}
    else showToast(_srv(res.error,'ajs.error_guardar'),'error');
  });
}
function eliminarCliente(id,nombre){
  if(!confirm(_t('ajs.eliminar_cliente')+nombre+'"'))return;
  apiDelete('/api/clientes/'+id).then(res=>{
    if(res.success){showToast(_t('ajs.cliente_eliminado'),'success');renderClientes();}
    else showToast(_srv(res.error,'ajs.error_eliminar'),'error');
  });
}

/* ==========================================
   FACTURAS CFDI  (campos reales del API: FAC_*)
   ========================================== */
function cfdiMoney(v){return window.i18n.formatCurrency(v)}
function cfdiBadge(estado,modo){
  const e=(estado||'PENDIENTE').toUpperCase();
  const c={PENDIENTE:'badge-warning',TIMBRADA:'badge-success',CANCELADA:'badge-danger',CANCELACION_PENDIENTE:'badge-info',POR_CONFIRMAR:'badge-warning'};
  const txt={CANCELACION_PENDIENTE:_t('ajs.cancelacion_pendiente'),POR_CONFIRMAR:_t('ajs.confirmar')}[e]||_estado(e);
  let h='<span class="badge '+(c[e]||'badge-gray')+'">'+escHtml(txt)+'</span>';
  if(modo==='PRUEBA'||modo==='SANDBOX')h+=' <span class="badge badge-danger" title="'+_t('ajs.sin_validez_fiscal')+'">'+_t('cliente.badge_prueba')+'</span>';
  return h;
}
function cfdiDescargar(id,fmt){
  fetch(API_BASE+'/api/cfdi/facturas/'+id+'/'+fmt).then(r=>{
    if(!r.ok)return r.json().catch(()=>({})).then(j=>{
      // Sin archivo del PAC: se dice por que y se ofrece la representacion impresa.
      if(j.representacion){showToast(escHtml(_srv(j.error,'ajs.no_disponible')),'error');verFacturaCFDI(id);return null;}
      throw new Error(_srv(j.error,'ajs.no_disponible'));
    });
    const cd=r.headers.get('Content-Disposition')||'';const m=cd.match(/filename="([^"]+)"/);
    return r.blob().then(b=>({b:b,n:m?m[1]:('factura-'+id+'.'+fmt)}));
  }).then(o=>{if(!o)return;const a=document.createElement('a');a.href=URL.createObjectURL(o.b);a.download=o.n;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},500);})
    .catch(e=>showToast(escHtml(e.message),'error'));
}
/* Representacion impresa: ver, imprimir o guardar como PDF. Va por fetch, que
   ya lleva el token (js/auth.js), en vez de meterlo en la URL. La ventana se
   abre en el clic para que el navegador no la bloquee y se llena al llegar. */
function verFacturaCFDI(id){
  const w=window.open('','_blank');
  if(!w){showToast(_t('ajs.navegador_bloqueo_ventana_permite_ventan'),'error');return;}
  w.document.write('<p style="font-family:Arial,sans-serif">'+_t('ajs.cargando_factura')+'</p>');
  fetch(API_BASE+'/api/cfdi/facturas/'+parseInt(id,10)+'/representacion').then(r=>{
    if(!r.ok)return r.json().catch(()=>({})).then(j=>{throw new Error(_srv(j.error,'ajs.no_se_pudo_abrir_factura'));});
    return r.text();
  }).then(html=>{
    w.document.open();w.document.write(html);w.document.close();
    try{w.opener=null;}catch(e){}
  }).catch(e=>{try{w.close();}catch(_){}showToast(escHtml(_srv(e.message,'ajs.no_se_pudo_abrir_factura')),'error');});
}
function exportarXMLCFDI(){
  fetch(API_BASE+'/api/cfdi/facturas/export-xml').then(r=>{if(!r.ok)throw new Error(_t('ajs.no_se_pudo_exportar'));return r.blob();})
    .then(b=>{const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='facturas-cfdi.zip';document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},500);})
    .catch(e=>showToast(e.message,'error'));
}
function renderCFDIModo(){
  const el=document.getElementById('cfdi-modo-banner');if(!el)return;
  apiGet('/api/cfdi/status').then(res=>{
    const d=(res&&res.data)||{};
    if(!res.success){el.innerHTML='';return;}
    if(d.mode==='mock'){el.innerHTML='<div class="card" style="border-left:3px solid var(--danger);padding:12px 16px;margin-bottom:16px;font-size:13px;"><strong style="color:var(--danger);">'+_t('ajs.modo_prueba')+'</strong> '+_t('ajs.no_hay_llave_facturapi_facturas')+' <a href="fiscal-onboarding.html" style="color:var(--accent);text-decoration:underline;">'+_t('ajs.configuracion_fiscal')+'</a> '+_t('ajs.te_lleva_paso_a_paso')+'</div>';}
    else if(d.mode==='test'){el.innerHTML='<div class="card" style="border-left:3px solid var(--warning);padding:12px 16px;margin-bottom:16px;font-size:13px;"><strong style="color:var(--warning);">'+_t('ajs.llave_pruebas_facturapi')+'</strong> '+_t('ajs.se_timbra_certificados_prueba_sin')+''+(d.ok?'':' '+escHtml(d.message||''))+'</div>';}
    else if(d.ok===false){el.innerHTML='<div class="card" style="border-left:3px solid var(--danger);padding:12px 16px;margin-bottom:16px;font-size:13px;">FacturAPI: '+escHtml(_srv(d.message,'tracking.connection_error'))+'</div>';}
    else{el.innerHTML='';}
  });
}
function renderCFDI(){
  renderCFDIModo();
  apiGet('/api/cfdi/facturas').then(res=>{
    if(!res.data)return;
    DB_FACTURAS=res.data;
    const tbody=document.getElementById('cfdiTableBody');
    const el=id=>document.getElementById(id);
    const est=f=>(f.FAC_ESTATUS||'PENDIENTE').toUpperCase();
    const reales=DB_FACTURAS.filter(f=>!f.PRUEBA);
    if(el('cfdi-timbradas'))el('cfdi-timbradas').textContent=DB_FACTURAS.filter(f=>est(f)==='TIMBRADA').length;
    if(el('cfdi-pendientes'))el('cfdi-pendientes').textContent=DB_FACTURAS.filter(f=>['PENDIENTE','POR_CONFIRMAR'].includes(est(f))).length;
    if(el('cfdi-canceladas'))el('cfdi-canceladas').textContent=DB_FACTURAS.filter(f=>['CANCELADA','CANCELACION_PENDIENTE'].includes(est(f))).length;
    // Total facturado: solo timbradas con validez fiscal (las de PRUEBA no suman)
    if(el('cfdi-total'))el('cfdi-total').textContent=cfdiMoney(reales.filter(f=>est(f)==='TIMBRADA').reduce((a,f)=>a+parseFloat(f.FAC_TOTAL||0),0));
    if(!tbody)return;
    if(!DB_FACTURAS.length){tbody.innerHTML='<tr><td colspan="8" style="text-align:center;color:var(--text-muted);padding:24px;">'+_t('ajs.sin_facturas_usa_nueva_factura')+'</td></tr>';return;}
    tbody.innerHTML=DB_FACTURAS.slice(0,50).map(f=>{
      const id=parseInt(f.FAC_ID,10);
      const e=est(f);
      const folio=(f.FAC_SERIE||'')+'-'+(f.FAC_FOLIO||id);
      const uuid=(f.FAC_UUID||'').substring(0,8);
      const fecha=(f.FAC_FECHA_TIMBRADO||f.FAC_FECHA_EMISION)?_fmtDateTime(f.FAC_FECHA_TIMBRADO||f.FAC_FECHA_EMISION):'-';
      const msg=f.FAC_MENSAJE_PAC&&e==='PENDIENTE'?'<div style="font-size:10px;color:var(--danger);max-width:220px;">'+escHtml(f.FAC_MENSAJE_PAC)+'</div>':'';
      let acc='';
      if(e==='PENDIENTE')acc+='<button class="btn btn-success btn-sm" onclick="timbrarCFDI('+id+')" title="'+_t('ajs.timbrar')+'"><i class="fas fa-stamp" style="font-size:10px;"></i></button>';
      if(e==='POR_CONFIRMAR')acc+='<button class="btn btn-ghost btn-sm" onclick="timbrarCFDI('+id+',true)" title="'+_t('ajs.reintentar_timbrado_verifica_antes_factu')+'"><i class="fas fa-redo" style="font-size:10px;"></i></button>';
      acc+='<button class="btn btn-ghost btn-sm" onclick="verFacturaCFDI('+id+')" title="'+_t('ajs.ver_o_imprimir')+'"><i class="fas fa-print" style="font-size:10px;"></i></button>';
      if(e==='TIMBRADA'&&String(f.FAC_METODO_PAGO||'').toUpperCase()==='PPD'&&(f.FAC_TIPO||'I')==='I')
        acc+='<button class="btn btn-ghost btn-sm" onclick="registrarPagoCFDI('+id+')" title="'+_t('admin.cfdi_registrar_pago')+'"><i class="fas fa-hand-holding-usd" style="font-size:10px;"></i></button>';
      if(['TIMBRADA','CANCELADA','CANCELACION_PENDIENTE'].includes(e)){
        acc+='<button class="btn btn-ghost btn-sm" onclick="cfdiDescargar('+id+',\'pdf\')" title="PDF"><i class="fas fa-file-pdf" style="font-size:10px;"></i></button>';
        acc+='<button class="btn btn-ghost btn-sm" onclick="cfdiDescargar('+id+',\'xml\')" title="XML"><i class="fas fa-file-code" style="font-size:10px;"></i></button>';
      }
      if(e==='TIMBRADA')acc+='<button class="btn btn-danger btn-sm" onclick="cancelarCFDI('+id+')" title="'+_t('common.cancel')+'"><i class="fas fa-ban" style="font-size:10px;"></i></button>';
      if(e==='CANCELACION_PENDIENTE')acc+='<button class="btn btn-ghost btn-sm" onclick="refrescarCFDI('+id+')" title="'+_t('ajs.consultar_estado_cancelacion')+'"><i class="fas fa-sync" style="font-size:10px;"></i></button>';
      return '<tr>'+
        '<td style="font-weight:500;color:var(--accent);">'+escHtml(folio)+'</td>'+
        '<td style="font-size:11px;font-family:monospace;">'+escHtml(uuid||_t('ajs.sin_timbrar'))+'</td>'+
        '<td>'+escHtml(f.FAC_RECEPTOR_RAZON||'-')+msg+'</td>'+
        '<td>'+escHtml(f.FAC_RECEPTOR_RFC||'-')+'</td>'+
        '<td style="font-weight:500;">'+cfdiMoney(f.FAC_TOTAL)+'</td>'+
        '<td>'+escHtml(fecha)+'</td>'+
        '<td>'+cfdiBadge(e,f.FAC_MODO)+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+acc+'</div></td></tr>';
    }).join('');
  }).catch(()=>showToast(_t('ajs.error_cargando_facturas'),'error'));
}

/* Catalogos del SAT: se piden al servidor para no copiar las claves a mano. */
var CATALOGOS_SAT=null;
function cargarCatalogosSAT(){
  if(CATALOGOS_SAT)return Promise.resolve(CATALOGOS_SAT);
  return apiGet('/api/cfdi/catalogos-sat').then(res=>{
    CATALOGOS_SAT=res.data||null;
    return CATALOGOS_SAT;
  }).catch(()=>null);
}

function llenarSelectSAT(id,claves,vacio){
  const sel=document.getElementById(id);
  if(!sel||!claves)return;
  const actual=sel.value;
  sel.innerHTML=(vacio?'<option value="">'+vacio+'</option>':'')+
    Object.keys(claves).map(k=>'<option value="'+escHtml(k)+'">'+escHtml(k+' - '+claves[k])+'</option>').join('');
  if(actual)sel.value=actual;
}

function renderEmpresaFiscal(){
  cargarCatalogosSAT().then(cat=>{
    if(cat){
      llenarSelectSAT('fiscRegimen',cat.regimenes,'Selecciona...');
      llenarSelectSAT('cliRegimen',cat.regimenes,_t('ajs.sin_datos_fiscales'));
      llenarSelectSAT('cliUsoCfdi',cat.usos_cfdi,_t('ajs.g03_defecto'));
    }
    return apiGet('/api/cfdi/empresa-fiscal');
  }).then(res=>{
    const d=(res&&res.data)||{};CFDI_EMISOR=d;
    const set=(id,v)=>{const el=document.getElementById(id);if(el)el.value=v||'';};
    set('fiscRfc',d.FISC_RFC);
    set('fiscRazon',d.FISC_RAZON_SOCIAL);
    set('fiscRegimen',d.FISC_REGIMEN_FISCAL);
    set('fiscCp',d.FISC_CODIGO_POSTAL);
    set('fiscEmail',d.FISC_EMAIL);
    set('fiscClave',d.FISC_CLAVE_PROD_SERV||'78102203');
    set('fiscClaveCp',d.FISC_CLAVE_PROD_CP||'');
    // El estado va con la clave del SAT: el domicilio del origen de la Carta Porte lo exige.
    cargarCatalogosCP().then(cat=>{
      if(cat)llenarSelectCP('fiscEstado',cat.estados,_t('ajs.sin_especificar'));
      const el=document.getElementById('fiscEstado');
      if(el)el.value=d.FISC_ESTADO||'';
    });
    set('fiscUnidad',d.FISC_CLAVE_UNIDAD||'E48');
    set('fiscDesc',d.FISC_DESCRIPCION_SERVICIO);
  }).catch(()=>{});
}

function saveEmpresaFiscal(){
  const val=id=>{const el=document.getElementById(id);return el?el.value.trim():'';};
  const rfc=val('fiscRfc').toUpperCase(), razon=val('fiscRazon');
  const regimen=val('fiscRegimen'), cp=val('fiscCp');
  if(!rfc||!razon){showToast(_t('ajs.rfc_razon_social_son_obligatorios'),'error');return;}
  if(!regimen){showToast(_t('ajs.elige_regimen_fiscal_tal_como'),'error');return;}
  if(!/^[0-9]{5}$/.test(cp)){showToast(_t('ajs.codigo_postal_son_5_digitos'),'error');return;}
  const d=CFDI_EMISOR||{};
  apiPut('/api/cfdi/empresa-fiscal',{rfc:rfc,razonSocial:razon,regimenFiscal:regimen,
    codigoPostal:cp,email:val('fiscEmail'),
    claveProdServ:val('fiscClave'),claveUnidad:val('fiscUnidad'),claveProdCp:val('fiscClaveCp'),
    // Si el catalogo de estados aun no carga, no se manda: asi no se borra el guardado.
    ...(function(){const e=document.getElementById('fiscEstado');
        return (e&&e.options.length>1)?{estado:e.value}:{};})(),
    descripcionServicio:val('fiscDesc'),
    colonia:d.FISC_COLONIA,calle:d.FISC_CALLE,numeroExterior:d.FISC_NUMERO_EXTERIOR,municipio:d.FISC_MUNICIPIO,
    estado:d.FISC_ESTADO,telefono:d.FISC_TELEFONO,
    tipoPersona:rfc.length===12?'M':'F'}).then(res=>{
    if(res.success){showToast(_t('ajs.datos_fiscales_guardados_ya_puedes'),'success');renderEmpresaFiscal();}
    else showToast(escHtml(_srv(res.error,'ajs.error_guardar')),'error');
  });
}

function timbrarCFDI(id,forzar){
  if(forzar&&!confirm(_t('ajs.pac_no_confirmo_timbrado_anterior')))return;
  apiPost('/api/cfdi/facturas/'+id+'/timbrar',forzar?{forzar:true}:{}).then(res=>{
    if(res.success){showToast(escHtml(_srv(res.message,'admin.factura_timbrada')),res.mode==='mock'||res.mode==='test'?'info':'success');renderCFDI();}
    else{showToast(escHtml(_srv(res.error,'ajs.error_timbrar')),'error');renderCFDI();}
  });
}
function cancelarCFDI(id){
  const m=document.getElementById('modalCancelarCFDI');if(!m)return;
  m.setAttribute('data-fac',id);
  const sel=document.getElementById('cfdiCancelMotivo');if(sel)sel.value='02';
  const sus=document.getElementById('cfdiCancelSustituye');
  if(sus){sus.innerHTML='<option value="">'+_t('ajs.selecciona_factura_sustituye')+'</option>'+DB_FACTURAS.filter(f=>(f.FAC_ESTATUS||'')==='TIMBRADA'&&parseInt(f.FAC_ID,10)!==id).map(f=>'<option value="'+parseInt(f.FAC_ID,10)+'">'+escHtml((f.FAC_SERIE||'')+'-'+(f.FAC_FOLIO||'')+' '+(f.FAC_RECEPTOR_RAZON||''))+'</option>').join('');}
  cfdiMotivoCambio();openModal('modalCancelarCFDI');
}
function cfdiMotivoCambio(){
  const w=document.getElementById('cfdiCancelSustWrap');const sel=document.getElementById('cfdiCancelMotivo');
  if(w&&sel)w.style.display=sel.value==='01'?'block':'none';
}
function confirmarCancelarCFDI(){
  const m=document.getElementById('modalCancelarCFDI');const id=parseInt(m.getAttribute('data-fac'),10);
  const motivo=document.getElementById('cfdiCancelMotivo').value;
  const body={motivo:motivo};
  if(motivo==='01'){const s=document.getElementById('cfdiCancelSustituye').value;if(!s){showToast(_t('ajs.motivo_01_requiere_factura_sustituye'),'error');return;}body.sustituyeFacId=parseInt(s,10);}
  apiPost('/api/cfdi/facturas/'+id+'/cancelar',body).then(res=>{
    if(res.success||res.estatus){showToast(escHtml(_srv(res.message, 'ajs.solicitud_enviada')),res.success?'success':'error');closeModal('modalCancelarCFDI');renderCFDI();}
    else showToast(escHtml(_srv(res.error,'ajs.error_cancelar')),'error');
  });
}
function refrescarCFDI(id){
  apiPost('/api/cfdi/facturas/'+id+'/estado',{}).then(res=>{
    if(res.success){showToast(''+_t('common.status')+' '+escHtml(res.estatus),'info');renderCFDI();}else showToast(escHtml(_srv(res.error,'common.error')),'error');
  });
}
/* --- Datos fiscales del emisor: una sola tarjeta (renderEmpresaFiscal / saveEmpresaFiscal) --- */
var CFDI_EMISOR=null;
/* Series de folios: sin una serie activa el timbrado responde "No hay folios
   disponibles" y hasta ahora no habia donde darla de alta. */
function renderFolios(){
  apiGet('/api/cfdi/folios').then(res=>{
    const act=((res&&res.data)||[]).filter(f=>String(f.FOL_ESTATUS||'').toUpperCase()==='ACTIVO')[0];
    const set=(id,v)=>{const el=document.getElementById(id);if(el&&v!==undefined&&v!==null)el.value=v;};
    if(act){set('folSerie',act.FOL_SERIE);set('folSiguiente',act.FOL_SIGUIENTE);}
  }).catch(()=>{});
}

function saveFolios(){
  const val=id=>{const el=document.getElementById(id);return el?String(el.value).trim():'';};
  const serie=val('folSerie').toUpperCase();
  const inicio=parseInt(val('folSiguiente')||'1',10);
  if(!serie){showToast(_t('ajs.escribe_serie_ejemplo'),'error');return;}
  if(!(inicio>=1)){showToast(_t('ajs.folio_inicial_es_numero_mayor'),'error');return;}
  apiPost('/api/cfdi/folios',{serie:serie,inicio:inicio}).then(res=>{
    if(res.success){showToast(escHtml(_srv(res.message,'ajs.serie_guardada')),'success');renderFolios();}
    else showToast(escHtml(_srv(res.error,'ajs.error_guardar_serie')),'error');
  });
}

function cargarEmisorCFDI(){renderEmpresaFiscal();renderFolios();}
function guardarEmisorCFDI(){saveEmpresaFiscal();}
/* --- Alta de factura: desde pedido entregado o manual --- */
function nuevaFacturaCFDI(){
  const body=document.getElementById('cfdiConceptosBody');if(body)body.innerHTML='';
  ['cfdiRfc','cfdiRazon','cfdiCp','cfdiEmail','cfdiNotas'].forEach(i=>{const e=document.getElementById(i);if(e)e.value='';});
  // Regimen y uso NO llevan valor por defecto: sin RFC capturado se toman los
  // del cliente del pedido (antes 601/G03 del formulario pisaban su regimen real).
  const r=document.getElementById('cfdiRegimen');if(r)r.value='';
  const u=document.getElementById('cfdiUso');if(u)u.value='';
  cargarCatalogosSAT().then(cat=>{
    if(!cat)return;
    llenarSelectSAT('cfdiRegimen',cat.regimenes,_t('admin.cliente_pedido'));
    llenarSelectSAT('cfdiUso',cat.usos_cfdi,_t('admin.cliente_pedido'));
  });
  // Forma y metodo "segun el pedido": pagado -> PUE con su forma; sin pagar -> PPD con forma 99.
  const mp=document.getElementById('cfdiMetodoPago');if(mp)mp.value='';
  const fp=document.getElementById('cfdiFormaPago');if(fp)fp.value='';
  document.getElementById('cfdiOrigen').value='pedido';cfdiOrigenCambio();cfdiRfcCambio();
  const sel=document.getElementById('cfdiPedido');
  sel.innerHTML='<option value="">'+_t('ajs.cargando_pedidos_entregados')+'</option>';
  CFDI_FACTURABLES=[];cfdiPreviewPedido();
  // El servidor da los entregados, con importe y sin factura viva, con la vista
  // previa calculada con las mismas reglas con que se factura.
  apiGet('/api/cfdi/pedidos-facturables').then(res=>{
    CFDI_FACTURABLES=(res&&res.data)||[];
    sel.innerHTML=CFDI_FACTURABLES.length?'<option value="">'+_t('ajs.selecciona_pedido_2')+'</option>'+CFDI_FACTURABLES.map(p=>{
      const rec=((p.VISTA||{}).receptor)||{};
      const quien=rec.publico_general?(p.PED_CLIENTE_NOMBRE||_t('ajs.publico_general')):(rec.nombre||p.PED_CLIENTE_NOMBRE||'');
      return '<option value="'+parseInt(p.PED_ID,10)+'">'+escHtml((p.PED_NUMERO||('#'+p.PED_ID))+' - '+quien+' - '+cfdiMoney(p.PED_COSTO_TOTAL))+'</option>';
    }).join(''):'<option value="">'+_t('ajs.no_hay_pedidos_entregados_sin')+'</option>';
    cfdiPreviewPedido();
  }).catch(()=>{sel.innerHTML='<option value="">'+_t('ajs.error_cargando_pedidos')+'</option>';});
  cfdiAgregarConcepto();
  openModal('modalNuevaFacturaCFDI');
}
function cfdiOrigenCambio(){
  const manual=document.getElementById('cfdiOrigen').value==='manual';
  document.getElementById('cfdiPedidoWrap').style.display=manual?'none':'block';
  document.getElementById('cfdiConceptosWrap').style.display=manual?'block':'none';
  const pv=document.getElementById('cfdiPedidoPreview');if(pv)pv.style.display=manual?'none':'block';
  const mp=document.getElementById('cfdiMetodoPago');
  if(mp&&mp.options.length&&mp.options[0].value==='')mp.options[0].textContent=manual?_t('ajs.pue_si_no_eliges'):_t('admin.segun_pedido');
}
/* Vista previa de la factura del pedido: a quien, importe con IVA, forma y
   metodo de pago y avisos. La calcula el servidor (pedidos-facturables). */
var CFDI_FACTURABLES=[];
function cfdiDescSAT(cat,k){
  const c=(CATALOGOS_SAT||{})[cat]||{};
  return k?(c[k]?k+' - '+c[k]:k):'';
}
function cfdiPreviewPedido(){
  const sel=document.getElementById('cfdiPedido');const pv=document.getElementById('cfdiPedidoPreview');
  if(!sel||!pv)return;
  const p=CFDI_FACTURABLES.find(x=>String(x.PED_ID)===String(sel.value));
  if(!p||!p.VISTA){pv.innerHTML='';return;}
  const v=p.VISTA;const rec=v.receptor||{};
  const quien=rec.publico_general?_t('ajs.publico_general_2')+escHtml(rec.rfc||'')+')':escHtml(rec.nombre||'')+' ('+escHtml(rec.rfc||'')+')';
  const forma=v.forma_pago?escHtml(v.forma_pago+' '+(v.forma_pago_desc||'')):_t('ajs.sin_reconocer');
  const metodo=v.metodo_pago==='PPD'?_t('ajs.ppd_pendiente_pago'):(v.metodo_pago==='PUE'?_t('ajs.pue_pagado'):'-');
  let h='<b>'+_t('ajs.se_factura')+'</b> '+quien+'<br>';
  if(!rec.publico_general)h+='<b>'+_t('ajs.regimen')+'</b> '+escHtml(cfdiDescSAT('regimenes',rec.regimen)||_t('ajs.sin_capturar'))+' &middot; <b>'+_t('ajs.uso_cfdi_corto')+'</b> '+escHtml(cfdiDescSAT('usos_cfdi',rec.uso_cfdi)||'-')+' &middot; <b>'+_t('ajs.cp_corto')+'</b> '+escHtml(rec.cp||_t('ajs.sin_capturar'))+'<br>';
  h+='<b>'+_t('fiscal.amount')+'</b> '+cfdiMoney(v.total)+' ('+_t('ajs.subtotal_iva',{subtotal:cfdiMoney(v.subtotal),iva:cfdiMoney(v.iva)})+')<br>'+
    '<b>'+_t('ajs.pago')+'</b> '+forma+' &middot; '+metodo;
  (v.avisos||[]).forEach(a=>{h+='<br><span style="color:var(--warning,#f59e0b);">'+escHtml(_srv(a))+'</span>';});
  h+='<div style="font-size:11px;color:var(--text-muted);margin-top:4px;">'+_t('ajs.si_capturas_rfc_abajo_se')+'</div>';
  pv.innerHTML=h;
}
function cfdiRfcCambio(){
  const rfc=(document.getElementById('cfdiRfc').value||'').trim().toUpperCase();
  const gen=!rfc||rfc.startsWith('XAXX')||rfc.startsWith('XEXX');
  ['cfdiRegimen','cfdiUso','cfdiCp'].forEach(i=>{const e=document.getElementById(i);if(e)e.disabled=gen;});
}
function cfdiAgregarConcepto(){
  const body=document.getElementById('cfdiConceptosBody');if(!body)return;
  const tr=document.createElement('tr');
  tr.innerHTML='<td><input class="input cfdi-c-desc" placeholder="'+_t('tenant.th_descripcion')+'"></td><td><input class="input cfdi-c-cant" type="number" min="0.01" step="0.01" value="1" style="width:70px"></td><td><input class="input cfdi-c-precio" type="number" min="0.01" step="0.01" placeholder="0.00" style="width:100px"></td><td><select class="input cfdi-c-iva" style="width:80px"><option value="0.16">16%</option><option value="0.08">8%</option><option value="0">0%</option></select></td><td><button class="btn btn-ghost btn-sm" onclick="this.closest(\'tr\').remove()"><i class="fas fa-times"></i></button></td>';
  body.appendChild(tr);
}
function guardarFacturaCFDI(timbrar){
  const origen=document.getElementById('cfdiOrigen').value;
  const v=id=>(document.getElementById(id).value||'').trim();
  const data={receptorRfc:v('cfdiRfc').toUpperCase(),receptorRazon:v('cfdiRazon'),receptorRegimen:v('cfdiRegimen'),receptorUsoCfdi:v('cfdiUso'),receptorCp:v('cfdiCp'),receptorEmail:v('cfdiEmail'),formaPago:v('cfdiFormaPago'),metodoPago:v('cfdiMetodoPago'),notas:v('cfdiNotas')};
  const conRfc=!!data.receptorRfc&&!/^X[AE]XX/.test(data.receptorRfc);
  if(conRfc){
    // Receptor capturado a mano: su regimen y su uso los elige quien factura, no se inventan.
    if(!data.receptorRegimen){showToast(_t('ajs.elige_regimen_fiscal_receptor_como'),'error');return;}
    if(!data.receptorUsoCfdi){showToast(_t('ajs.elige_uso_cfdi_receptor'),'error');return;}
  }
  if(origen==='pedido'){
    const p=v('cfdiPedido');if(!p){showToast(_t('ajs.selecciona_pedido_2'),'error');return;}
    data.pedId=parseInt(p,10);
    // Sin RFC capturado el receptor es el cliente del pedido, con SU regimen, uso y CP.
    if(!data.receptorRfc){delete data.receptorRfc;delete data.receptorRazon;delete data.receptorRegimen;delete data.receptorUsoCfdi;delete data.receptorCp;}
  }else{
    data.ivaIncluido=document.getElementById('cfdiIvaIncluido').checked;
    data.conceptos=[...document.querySelectorAll('#cfdiConceptosBody tr')].map(tr=>({descripcion:tr.querySelector('.cfdi-c-desc').value.trim(),cantidad:parseFloat(tr.querySelector('.cfdi-c-cant').value),precioUnitario:parseFloat(tr.querySelector('.cfdi-c-precio').value),tasaIva:parseFloat(tr.querySelector('.cfdi-c-iva').value)}));
    if(!data.conceptos.length){showToast(_t('ajs.agrega_menos_concepto'),'error');return;}
  }
  ['formaPago','metodoPago','receptorRegimen','receptorUsoCfdi','receptorEmail'].forEach(k=>{if(!data[k])delete data[k];});
  apiPost('/api/cfdi/facturas',data).then(res=>{
    if(!res.success){showToast(escHtml(_srv(res.error,'ajs.no_se_pudo_crear_factura')),'error');return;}
    closeModal('modalNuevaFacturaCFDI');
    showToast(escHtml(_srv(res.message,'ajs.factura_creada')+' - '+_t('common.total')+' '+cfdiMoney(res.total)),'success');
    if(timbrar&&res.fac_id)timbrarCFDI(res.fac_id);else renderCFDI();
  });
}

/* ==========================================
   PAGOS
   ========================================== */
/* ==========================================
   LIQUIDACION DE EFECTIVO (cobros contra entrega de los choferes)
   ========================================== */
function _liqMonto(v,moneda){
  try{return new Intl.NumberFormat(window.i18n._getLocale?window.i18n._getLocale():window.i18n.lang,{style:'currency',currency:moneda||window.i18n.getMoneda()}).format(Number(v)||0);}catch(e){return formatCurrency(v);}
}
function cargarLiquidaciones(){
  apiGet('/api/cod/dashboard').then(res=>{
    const d=(res&&res.success&&res.data)||{};
    const mon=d.moneda||res.moneda;
    const enMano=document.getElementById('liq-en-mano');
    const hold=d.holdings||{};
    if(enMano)enMano.textContent=_liqMonto(hold.total!=null?hold.total:hold.TOTAL,mon);
    const box=document.getElementById('liq-choferes');if(!box)return;
    const cs=d.choferes_con_cobros||[];
    box.innerHTML=cs.length?cs.map(c=>'<div style="display:flex;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid var(--border-primary);font-size:12px;" data-liq-cho="'+Number(c.CHO_ID)+'">'+
      '<div style="flex:1;"><strong>'+escHtml(((c.CHO_NOMBRE||'')+' '+(c.CHO_APELLIDO||'')).trim())+'</strong> · '+window.i18n.formatNumber(Number(c.pedidos||c.PEDIDOS||0))+' '+escHtml(_t('liq.col_cobros').toLowerCase())+' · <strong>'+escHtml(_liqMonto(c.total||c.TOTAL,mon))+'</strong></div>'+
      '<button class="btn btn-primary btn-sm" onclick="generarLiquidacion('+Number(c.CHO_ID)+')"><i class="fas fa-file-invoice-dollar" style="font-size:10px;"></i> '+escHtml(_t('liq.generar'))+'</button></div>').join('')
      :'<div style="font-size:12px;color:var(--text-muted);">'+escHtml(_t('liq.sin_efectivo'))+'</div>';
  });
  apiGet('/api/settlements').then(res=>{
    const tb=document.getElementById('liq-body');if(!tb)return;
    const filas=(res&&res.data)||[];
    tb.innerHTML=filas.length?filas.map(s=>{
      const mon=s.SETTLE_MONEDA;
      const falta=Math.max(0,Number(s.SETTLE_TOTAL_A_DEPOSITAR||0)-Number(s.SETTLE_DEPOSITADO||0));
      const est=String(s.SETTLE_ESTATUS||'PENDIENTE').toUpperCase();
      return '<tr data-liq="'+Number(s.SETTLE_ID)+'" data-estatus="'+escHtml(est)+'"><td>'+escHtml(_fmtDate?_fmtDate(s.SETTLE_CREATED):String(s.SETTLE_CREATED||''))+'</td>'+
        '<td>'+escHtml(((s.CHO_NOMBRE||'')+' '+(s.CHO_APELLIDO||'')).trim())+'</td>'+
        '<td>'+window.i18n.formatNumber(Number(s.SETTLE_TOTAL_PEDIDOS||0))+'</td>'+
        '<td>'+escHtml(_liqMonto(s.SETTLE_TOTAL_COD,mon))+'</td><td>'+escHtml(_liqMonto(s.SETTLE_TOTAL_COMISION,mon))+'</td>'+
        '<td><strong>'+escHtml(_liqMonto(s.SETTLE_TOTAL_A_DEPOSITAR,mon))+'</strong></td><td>'+escHtml(_liqMonto(s.SETTLE_DEPOSITADO,mon))+'</td>'+
        '<td>'+escHtml(_liqMonto(falta,mon))+'</td><td>'+Utils.badge(est)+'</td>'+
        '<td>'+(est==='COMPLETADO'?'':'<button class="btn btn-ghost btn-sm" onclick="registrarDepositoLiquidacion('+Number(s.SETTLE_ID)+','+falta+','+jsArg(mon||'')+')"><i class="fas fa-piggy-bank" style="font-size:10px;"></i> '+escHtml(_t('liq.registrar_deposito'))+'</button>')+'</td></tr>';
    }).join(''):'<tr><td colspan="10" style="text-align:center;color:var(--text-muted);padding:14px;">'+escHtml(_t('liq.sin_liquidaciones'))+'</td></tr>';
  });
}
function generarLiquidacion(choId){
  apiPost('/api/settlements/generate',{cho_id:choId}).then(res=>{
    if(res&&res.success){showToast(_t('liq.generada',{pedidos:window.i18n.formatNumber(res.pedidos||0),monto:_liqMonto(res.a_depositar)}),'success');cargarLiquidaciones();}
    else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}
function registrarDepositoLiquidacion(id,falta,moneda){
  const v=prompt(_t('liq.prompt_monto',{falta:_liqMonto(falta,moneda)}),String(falta));if(v===null)return;
  const ref=prompt(_t('liq.prompt_ref'),'');if(ref===null)return;
  apiPost('/api/settlements/'+Number(id)+'/deposit',{monto:parseFloat(String(v).replace(',','.')),referencia:ref}).then(res=>{
    if(res&&res.success){showToast(_srv(res.message,'ajs.guardado'),'success');cargarLiquidaciones();}
    else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}

function renderPagos(){
  cargarLiquidaciones();
  apiGet('/api/pagos/transacciones').then(res=>{
    if(!res.data)return;
    DB_PAGOS=res.data;
    const tbody=document.getElementById('pagosTableBody');

    const cobrado=DB_PAGOS.filter(p=>(p.TRP_ESTATUS||p.PAG_ESTADO||'')==='PAGADO'||(p.TRP_ESTATUS||'')==='COMPLETADO').reduce((a,p)=>a+parseFloat(p.TRP_MONTO||p.PAG_MONTO||p.monto||0),0);
    const pendiente=DB_PAGOS.filter(p=>(p.TRP_ESTATUS||p.PAG_ESTADO||'')==='PENDIENTE').reduce((a,p)=>a+parseFloat(p.TRP_MONTO||p.PAG_MONTO||p.monto||0),0);
    const el=id=>document.getElementById(id);
    if(el('pag-cobrado'))el('pag-cobrado').textContent=formatCurrency(cobrado);
    if(el('pag-pendiente'))el('pag-pendiente').textContent=formatCurrency(pendiente);

    if(!tbody)return;
    tbody.innerHTML=DB_PAGOS.slice(0,30).map(p=>{
      const id=p.TRP_ID||p.PAG_ID||p.id;
      const cliente=p.CLI_NOMBRE||p.cliente||'-';
      const monto=p.TRP_MONTO||p.PAG_MONTO||p.monto||0;
      const metodo=p.TRP_METODO||p.PAG_METODO||p.metodo||'-';
      const ref=p.TRP_NUM_REFERENCIA||p.PAG_REFERENCIA||p.referencia||'-';
      const fecha=(p.TRP_FECHA_REGISTRO||p.PAG_FECHA||p.fecha)?_fmtDateTime(p.TRP_FECHA_REGISTRO||p.PAG_FECHA||p.fecha):'-';
      const estado=(p.TRP_ESTATUS||p.PAG_ESTADO||p.estado||'PENDIENTE');
      return '<tr>'+
        '<td>#'+id+'</td>'+
        '<td>'+cliente+'</td>'+
        '<td style="font-weight:500;">'+formatCurrency(monto)+'</td>'+
        '<td>'+metodo+'</td>'+
        '<td style="font-family:monospace;font-size:11px;">'+ref+'</td>'+
        '<td>'+fecha+'</td>'+
        '<td>'+statusBadge(estado.toLowerCase())+'</td>'+
        '<td><button class="btn btn-ghost btn-sm" onclick="eliminarPago('+id+')" title="'+_t('common.delete')+'" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button></td>'+
        '</tr>';
    }).join('');
  }).catch(()=>showToast(_t('ajs.error_cargando_pagos'),'error'));
}

function eliminarPago(id){
  if(!confirm(_t('ajs.eliminar_pago')+id+'?'))return;
  apiDelete('/api/pagos/transacciones/'+id).then(res=>{
    if(res.success){showToast(_t('ajs.pago_eliminado'),'success');renderPagos();}
    else showToast(_srv(res.error,'ajs.error_eliminar'),'error');
  });
}

/* ==========================================
   SaaS / BILLING
   ========================================== */
let billingData = null;

function loadBilling() {
  // Load current billing state
  apiGet('/api/billing/estado').then(res => {
    if (!res.success || !res.data) return;
    billingData = res.data;
    DB_SAAS = res.data;

    const planName = document.getElementById('billing-plan-name');
    const planPrice = document.getElementById('billing-plan-price');
    const statusDot = document.getElementById('billing-status-dot');
    const statusText = document.getElementById('billing-status-text');
    const fechaInicio = document.getElementById('billing-fecha-inicio');
    const proximoCobro = document.getElementById('billing-proximo-cobro');
    const usoPedidos = document.getElementById('billing-uso-pedidos');
    const usoChoferes = document.getElementById('billing-uso-choferes');
    const usoUsuarios = document.getElementById('billing-uso-usuarios');

    if (planName) planName.textContent = billingData.plan_nombre || 'Starter';
    // El plan se cobra en la moneda del pais de la empresa (MXN en Mexico).
    if (planPrice) planPrice.textContent = window.i18n.formatMoney(billingData.precio_mensual || 999, billingData.moneda || 'MXN') + _t('ui.por_mes');

    const estados = {ACTIVA: [_t('saas.estado_activo'), 'var(--success)'], TRIAL: [_t('ajs.prueba_gratis'), 'var(--accent)'],
      EN_MORA: [_t('ajs.pago_pendiente'), 'var(--warning)'], SUSPENDIDA: [_t('ajs.pausada_falta_pago'), 'var(--danger)'],
      CANCELADA: [_t('orders.statuses.cancelled'), 'var(--danger)']};
    const est = estados[billingData.estado_suscripcion] || [_t('ajs.sin_suscripcion'), 'var(--warning)'];
    let estTxt = est[0];
    if (billingData.cancelar_al_fin && billingData.estado_suscripcion === 'ACTIVA') estTxt = _t('ajs.activa_no_se_renovara');
    if (statusDot) statusDot.style.background = est[1];
    if (statusText) statusText.textContent = estTxt;

    const metodo = billingData.metodo_pago ? ' · ' + billingData.metodo_pago : '';
    if (fechaInicio) fechaInicio.textContent = ''+_t('ajs.vigente_hasta')+' ' + (billingData.fecha_fin || '--') + metodo;
    if (proximoCobro) proximoCobro.textContent = billingData.renovacion_automatica
      ? ''+_t('ajs.proximo_cobro_automatico')+' ' + (billingData.proximo_cobro || '--')
      : ''+_t('ajs.total_pagado')+' ' + formatCurrency(billingData.monto_completado || 0);

    const btnPortal = document.getElementById('billing-btn-portal');
    if (btnPortal) btnPortal.style.display = billingData.tarjeta_registrada ? '' : 'none';
    const btnReanudar = document.getElementById('billing-btn-reanudar');
    if (btnReanudar) btnReanudar.style.display = billingData.cancelar_al_fin ? '' : 'none';

    const alerta = document.getElementById('billing-alerta');
    const lic = billingData.licencia || {};
    if (alerta) {
      if (!lic.ok && lic.mensaje) {
        alerta.style.display = '';
        alerta.textContent = _srv(lic.mensaje) + (lic.pagable ? ' '+_t('ajs.usa_pagar_ahora_reactivar_cuenta')+'' : '');
      } else if (billingData.estado_suscripcion === 'EN_MORA') {
        alerta.style.display = '';
        alerta.textContent = _t('ajs.no_pudimos_cobrar_plan_reintentaremos');
      } else {
        alerta.style.display = 'none';
      }
    }

    // Usage - real data from API (null = ilimitado)
    const lim = v => (v === null || v === undefined) ? '∞' : v;
    if (usoPedidos) usoPedidos.textContent = (billingData.pedidos_usados || 0) + '/' + lim(billingData.limite_pedidos_mes);
    if (usoChoferes) usoChoferes.textContent = (billingData.choferes || 0) + '/' + lim(billingData.limite_choferes);
    if (usoUsuarios) usoUsuarios.textContent = (billingData.usuarios || 0) + '/' + lim(billingData.limite_usuarios);
  }).catch(() => {});

  // Load payment history
  apiGet('/api/billing/pagos').then(res => {
    if (!res.success || !res.data) return;
    const tbody = document.getElementById('billingPagosTableBody');
    if (!tbody) return;

    if (res.data.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:24px;">'+_t('admin.sin_pagos_registrados')+'</td></tr>';
      return;
    }

    tbody.innerHTML = res.data.map(p => {
      const fecha = p.TRP_FECHA_REGISTRO || p.COB_FECHA_COBRO || '-';
      const monto = formatCurrency(p.TRP_MONTO || p.COB_MONTO || 0);
      const metodo = p.TRP_METODO || p.COB_METODO_PAGO || '-';
      const ref = p.TRP_NUM_REFERENCIA || p.COB_REFERENCIA_PAGO || '-';
      const estatus = (p.TRP_ESTATUS || p.COB_ESTATUS || 'PENDIENTE').toLowerCase();
      return '<tr>' +
        '<td>' + escHtml(fecha) + '</td>' +
        '<td style="font-weight:500;color:var(--success);">' + monto + '</td>' +
        '<td>' + escHtml(metodo) + '</td>' +
        '<td>' + escHtml(ref) + '</td>' +
        '<td>' + statusBadge(estatus) + '</td>' +
        '</tr>';
    }).join('');
  }).catch(() => {});

  // Planes desde la fuente unica (SAAS_PLANES)
  apiGet('/api/billing/planes').then(res => {
    if (res.success && Array.isArray(res.data) && res.data.length) renderPlanesBilling(res.data);
  }).catch(() => {});

  // Init charts
  initBillingCharts();
}

function renderPlanesBilling(planes) {
  const el = document.getElementById('billing-planes');
  if (!el) return;
  const t = v => (typeof escHtml === 'function') ? escHtml(String(v)) : String(v).replace(/[<>&"']/g, '');
  const n = v => (v === null || v === undefined) ? _t('ajs.ilimitados') : Number(v).toLocaleString(_loc());
  const actual = billingData && billingData.plan_actual;
  if (planes[0] && planes[0].metodos) METODOS_PLAN = planes[0].metodos;
  el.innerHTML = planes.map(p => {
    const esActual = p.id === actual;
    return '<div class="plan-card' + (esActual ? ' featured' : '') + '">' +
      '<h3 style="font-size:15px;font-weight:600;margin-bottom:4px;">' + t(p.name) + '</h3>' +
      '<div style="font-size:28px;font-weight:600;">' + window.i18n.formatMoney(p.precio !== undefined ? p.precio : p.price_mxn, p.moneda || 'MXN') +
      '<span style="font-size:12px;color:var(--text-muted);font-weight:400;">'+_t('ui.por_mes')+'</span></div>' +
      '<div style="text-align:left;font-size:12px;color:var(--text-secondary);line-height:2.2;margin-top:12px;">' +
      '<div>' + n(p.max_pedidos_mes) + ' '+_t('ajs.pedidos_mes')+'</div>' +
      '<div>' + n(p.max_choferes) + ' '+_t('nav.drivers')+'</div>' +
      '<div>' + n(p.max_usuarios) + ' '+_t('saas.nav_usuarios')+'</div></div>' +
      '<div style="margin-top:16px;padding-top:16px;border-top:1px solid var(--border-primary);">' +
      '<button class="btn ' + (esActual ? 'btn-ghost' : 'btn-primary') + '" style="width:100%;" onclick="selectPlan(\'' + t(p.id) + '\')">' +
      (esActual ? _t('ajs.pagar_renovar') : _t('admin.seleccionar')) + '</button></div></div>';
  }).join('');
}

/* Elige como pagar y abre el checkout real. La suscripcion se activa sola
   cuando la pasarela confirma el pago (webhook). */
let METODOS_PLAN = null;
/* Fuera de Mexico: las opciones que el servidor dice para el pais de la empresa
   (tarjeta y debitos locales que se renuevan solos; Konbini, Boleto, PIX... como
   pago de un mes; Mercado Pago donde opera). */
function elegirMetodoPagoPais() {
  const ops = METODOS_PLAN || [];
  const clave = m => ['pais', 'pago_' + m].join('.');
  const etq = o => o.provider === 'mercadopago' ? _t(o.recurrente ? 'pais.pago_mp_recurrente' : 'pais.pago_mp_unico')
    : _t(clave(o.metodo)) + ' — ' + _t(o.recurrente ? 'pais.pago_se_renueva' : 'pais.pago_un_mes');
  const texto = _t('ajs.como_quieres_pagar') + ops.map((o, i) => '\n' + (i + 1) + ') ' + etq(o)).join('');
  const n = parseInt(prompt(texto, '1'), 10);
  const o = ops[n - 1];
  if (!o) return null;
  return o.provider === 'mercadopago' ? {provider: 'mercadopago', recurrente: !!o.recurrente} : {provider: 'stripe', metodo: o.metodo};
}

function elegirMetodoPago() {
  if (METODOS_PLAN && METODOS_PLAN.length && !window.i18n.esMexico()) return elegirMetodoPagoPais();
  const opcion = prompt(_t('ajs.como_quieres_pagar') +
    _t('ajs.1_tarjeta_se_renueva_sola') +
    _t('ajs.2_oxxo_pago_efectivo_1') +
    _t('ajs.3_mercado_pago_pago_1') +
    _t('ajs.4_mercado_pago_se_renueva'), '1');
  const mapa = {
    '1': {provider: 'stripe', metodo: 'card'},
    '2': {provider: 'stripe', metodo: 'oxxo'},
    '3': {provider: 'mercadopago', recurrente: false},
    '4': {provider: 'mercadopago', recurrente: true}
  };
  return mapa[(opcion || '').trim()] || null;
}

function iniciarCheckout(planName) {
  const metodo = elegirMetodoPago();
  if (!metodo) return;
  apiPost('/api/billing/checkout', Object.assign({ plan: planName }, metodo)).then(res => {
    if (!res.success) { showToast(_srv(res.error,'ajs.no_se_pudo_iniciar_pago'), 'error'); return; }
    if (res.checkout_url) { window.location.href = res.checkout_url; return; }
    showToast(_srv(res.message,'ajs.plan_actualizado'), 'success');
    loadBilling();
  }).catch(() => showToast(_t('tracking.connection_error'), 'error'));
}

function abrirPortalPago() {
  apiPost('/api/billing/portal', {}).then(res => {
    if (res.success && res.portal_url) window.location.href = res.portal_url;
    else showToast(_srv(res.error,'ajs.no_se_pudo_abrir_portal'), 'error');
  }).catch(() => showToast(_t('tracking.connection_error'), 'error'));
}

function reanudarSuscripcion() {
  apiPost('/api/billing/reanudar', {}).then(res => {
    showToast(res.success ? (_srv(res.message, 'ajs.renovacion_reactivada')) : (_srv(res.error,'common.error')), res.success ? 'success' : 'error');
    loadBilling();
  }).catch(() => showToast(_t('tracking.connection_error'), 'error'));
}

/* Cuenta vencida o pausada por falta de pago: el login manda aqui (#billing). */
(function abrirBillingSiHaceFalta() {
  const params = new URLSearchParams(window.location.search);
  const pendiente = window.location.hash === '#billing' || sessionStorage.getItem('lm_billing_only') === '1';
  if (!pendiente && !params.get('billing')) return;
  const ir = () => {
    const nav = document.querySelector('.nav-item[data-section="billing"]');
    if (nav) nav.click();
    loadBilling();
    if (params.get('billing') === 'success') showToast(_t('ajs.pago_enviado_plan_se_activa'), 'success');
    if (params.get('billing') === 'cancel') showToast(_t('ajs.pago_cancelado'), 'info');
    if (params.get('billing') === 'simulado') showToast(_t('ajs.checkout_simulado', {plan: params.get('plan') || ''}), 'info');
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ir); else setTimeout(ir, 0);
})();

function selectPlan(planName) {
  if (!confirm(''+_t('ajs.deseas_contratar_o_cambiar_plan')+' ' + planName + '?')) return;
  iniciarCheckout(planName);
}

function cancelarSuscripcion() {
  if (!confirm(_t('ajs.seguro_deseas_cancelar_renovacion_plan'))) return;

  apiPost('/api/billing/cancelar', {}).then(res => {
    if (res.success) {
      showToast(_srv(res.message, 'ajs.renovacion_cancelada'), 'success');
      loadBilling();
    } else {
      showToast(_srv(res.error,'ajs.error_cancelando'), 'error');
    }
  }).catch(() => showToast(_t('tracking.connection_error'), 'error'));
}

function openUpgradeModal() {
  const el = document.getElementById('billing-planes');
  if (el) el.scrollIntoView({ behavior: 'smooth' });
  showToast(_t('ajs.elige_plan_lista'), 'info');
}

/* Pagar la mensualidad del plan actual (tambien reactiva una cuenta pausada). */
function pagarManual() {
  const plan = (billingData && billingData.plan_actual) || 'STARTER';
  iniciarCheckout(plan);
}

function initBillingCharts() {
  if(typeof Chart==='undefined')return;  // sin la libreria de graficas (CDN caido) el resto del panel sigue
  const isDark = getTheme() === 'dark';
  const textColor = isDark ? '#9ca3af' : '#6b7280';
  const gridColor = isDark ? 'rgba(75,85,99,0.3)' : 'rgba(209,213,219,0.5)';

  // Get real data from loaded billing state
  const usageData = [
    DB_SAAS?.limites?.pedidos_mes ? Math.round((DB_SAAS.pedidos_usados||0)/DB_SAAS.limites.pedidos_mes*100) : 0,
    DB_SAAS?.limites?.choferes ? Math.round((DB_SAAS.choferes||0)/DB_SAAS.limites.choferes*100) : 0,
    DB_SAAS?.limites?.usuarios ? Math.round((DB_SAAS.usuarios||0)/DB_SAAS.limites.usuarios*100) : 0
  ];
  const revenueData = DB_SAAS?.pagos?.length > 0
    ? DB_SAAS.pagos.slice(-6).map(p => p.monto || 0)
    : [DB_SAAS?.precio_mensual || 0];
  const revenueLabels = DB_SAAS?.pagos?.length > 0
    ? DB_SAAS.pagos.slice(-6).map(p => { const d = new Date(p.fecha); return d.toLocaleString(_loc(),{month:'short'}); })
    : [_t('ajs.actual')];

  // Usage chart
  const usageCtx = document.getElementById('chartUsageBilling');
  if (usageCtx && typeof Chart !== 'undefined') {
    if (window._usageBillingChart) window._usageBillingChart.destroy();
    window._usageBillingChart = new Chart(usageCtx, {
      type: 'doughnut',
      data: {
        labels: [_t('common.orders'), _t('nav.drivers'), _t('saas.nav_usuarios')],
        datasets: [{
          data: usageData,
          backgroundColor: ['var(--accent)', 'var(--success)', 'var(--warning)'],
          borderWidth: 0
        }]
      },
      options: {
        responsive: true,
        plugins: { legend: { position: 'bottom', labels: { color: textColor, font: { size: 11 } } } }
      }
    });
  }

  // Revenue chart
  const revCtx = document.getElementById('chartRevenueBilling');
  if (revCtx && typeof Chart !== 'undefined') {
    if (window._revBillingChart) window._revBillingChart.destroy();
    window._revBillingChart = new Chart(revCtx, {
      type: 'bar',
      data: {
        labels: revenueLabels,
        datasets: [{
          label: _t('reports.revenue'),
          data: revenueData,
          backgroundColor: 'var(--accent)',
          borderRadius: 4
        }]
      },
      options: {
        responsive: true,
        scales: {
          y: { beginAtZero: true, ticks: { color: textColor, font: { size: 10 } }, grid: { color: gridColor } },
          x: { ticks: { color: textColor, font: { size: 10 } }, grid: { display: false } }
        },
        plugins: { legend: { display: false } }
      }
    });
  }
}

/* ==========================================
   USUARIOS
   ========================================== */
function renderUsuarios(){
  apiGet('/api/usuarios').then(res=>{
    if(!res.data)return;
    DB_USUARIOS=res.data;
    const tbody=document.getElementById('usuariosTableBody');
    if(!tbody)return;

    tbody.innerHTML=DB_USUARIOS.map(u=>{
      const id=u.USU_ID||u.id;
      const nombre=u.USU_NOMBRE||u.nombre||'-';
      const usuario=u.USU_USUARIO||u.usuario||'-';
      const rol=u.USU_ROL||u.rol||'-';
      const email=u.USU_EMAIL||u.email||'-';
      const activo=u.USU_ACTIVO||u.activo||'S';
      return '<tr>'+
        '<td>#'+Number(id)+'</td>'+
        '<td style="font-weight:500;">'+escHtml(nombre)+'</td>'+
        '<td>'+escHtml(usuario)+'</td>'+
        '<td>'+planBadge(rol)+'</td>'+
        '<td>'+escHtml(email)+'</td>'+
        '<td>'+(activo==='S'?statusBadge('activo'):statusBadge('inactivo'))+'</td>'+
        '<td><div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarUsuario('+Number(id)+')" title="'+_t('common.edit')+'"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarUsuario('+Number(id)+','+jsArg(nombre)+')" title="'+_t('common.delete')+'" style="color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div></td></tr>';
    }).join('');
  }).catch(()=>showToast(_t('ajs.error_cargando_usuarios'),'error'));
}

function editarUsuario(id){
  const u=DB_USUARIOS.find(x=>(x.USU_ID||x.id)==id);
  if(!u)return showToast(_t('ajs.usuario_no_encontrado'),'error');
  const modal=document.getElementById('modalNuevoUsuario');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  inputs[0].value=u.USU_NOMBRE||'';
  inputs[1].value=u.USU_EMAIL||'';
  inputs[2].value=u.USU_ROL||'operacion';
  inputs[4].value='';
  inputs[5].value='';
  modal.setAttribute('data-editing',id);
  const hdr=modal.querySelector('.modal-header h3');
  if(hdr)hdr.textContent=_t('ajs.editar_usuario');
  const btn=modal.querySelector('.modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('common.refresh')+'';
  openModal('modalNuevoUsuario');
}

function saveUsuario(){
  const modal=document.getElementById('modalNuevoUsuario');
  if(!modal)return;
  const inputs=modal.querySelectorAll('input,select');
  const nombre=inputs[0].value.trim();
  const email=inputs[1].value.trim();
  const rol=inputs[2].value.toLowerCase();
  const password=inputs[4].value;
  const confirm=inputs[5].value;
  if(!nombre){showToast(_t('ajs.nombre_requerido'),'error');return;}
  const editingId=modal.getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  if(!isEdit&&!password){showToast(_t('ajs.password_requerido'),'error');return;}
  if(!isEdit&&password!==confirm){showToast(_t('ajs.passwords_no_coinciden'),'error');return;}
  const data={nombre:nombre,email:email,rol:rol};
  if(password)data.password=password;
  const promise=isEdit?apiPut('/api/usuarios/'+editingId,data):apiPost('/api/usuarios',data);
  promise.then(res=>{
    if(res.success){showToast(isEdit?_t('ajs.usuario_actualizado'):_t('ajs.usuario_creado'),'success');closeModal('modalNuevoUsuario');modal.removeAttribute('data-editing');renderUsuarios();}
    else if(!avisoLimitePlan(res))showToast(_srv(res.error,'ajs.error_guardar'),'error');
  });
}
function eliminarUsuario(id,nombre){
  if(!confirm(_t('ajs.eliminar_usuario')+nombre+'"'))return;
  apiDelete('/api/usuarios/'+id).then(res=>{
    if(res.success){showToast(_t('ajs.usuario_eliminado'),'success');renderUsuarios();}
    else showToast(_srv(res.error,'ajs.error_eliminar'),'error');
  });
}

/* ==========================================
   AUDIT
   ========================================== */
let allAuditData = [];

function renderAudit(){
  apiGet(`/api/audit?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(!res.data)return;
    allAuditData = res.data;
    // Populate user filter
    const users = [...new Set(res.data.map(a => a.AUD_USUARIO || a.usuario).filter(Boolean))];
    const userSelect = document.getElementById('audit-user');
    if (userSelect && userSelect.options.length <= 1) {
      users.forEach(u => { const opt = document.createElement('option'); opt.value = u; opt.textContent = u; userSelect.appendChild(opt); });
    }
    filterAudit();
  }).catch(()=>{});
}

function filterAudit(){
  const tbody = document.getElementById('auditTableBody');
  if (!tbody) return;
  const search = (document.getElementById('audit-search')?.value || '').toLowerCase();
  const type = document.getElementById('audit-type')?.value || '';
  const user = document.getElementById('audit-user')?.value || '';
  const date = document.getElementById('audit-date')?.value || '';
  let filtered = allAuditData;
  if (search) filtered = filtered.filter(a => (a.AUD_ACCION||'').toLowerCase().includes(search) || (a.AUD_DETALLE||'').toLowerCase().includes(search) || (a.AUD_USUARIO||'').toLowerCase().includes(search));
  if (type) filtered = filtered.filter(a => (a.AUD_ACCION||'').toUpperCase() === type);
  if (user) filtered = filtered.filter(a => (a.AUD_USUARIO||'') === user);
  if (date) filtered = filtered.filter(a => a.AUD_FECHA && a.AUD_FECHA.startsWith(date));
  tbody.innerHTML = filtered.slice(0,50).map(a=>{
    const ts=(a.AUD_FECHA||a.timestamp)?_fmtDateTime(a.AUD_FECHA||a.timestamp):'-';
    const usuario=a.AUD_USUARIO||a.usuario||'-';
    const accion=a.AUD_ACCION||a.accion||'-';
    const entidad=a.AUD_TABLA||a.AUD_ENTIDAD||a.entidad||'-';
    const detalle=a.AUD_DETALLE||a.detalle||'-';
    const ip=a.AUD_IP||'-';
    return '<tr>'+
      '<td style="font-size:12px;color:var(--text-muted);white-space:nowrap;">'+escHtml(ts)+'</td>'+
      '<td style="font-weight:500;">'+escHtml(usuario)+'</td>'+
      '<td>'+statusBadge(String(accion).toLowerCase())+'</td>'+
      '<td>'+escHtml(entidad)+'</td>'+
      '<td style="max-width:250px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="'+escHtml(detalle)+'">'+escHtml(detalle)+'</td>'+
      '<td style="font-size:11px;color:var(--text-muted);">'+escHtml(ip)+'</td>'+
      '</tr>';
  }).join('');
}

function exportAudit(){
  if (!allAuditData.length) return;
  const header = _t('ajs.timestamp_usuario_accion_entidad_detalle');
  const rows = allAuditData.map(a => `"${a.AUD_FECHA||''}","${a.AUD_USUARIO||''}","${a.AUD_ACCION||''}","${a.AUD_TABLA||''}","${(a.AUD_DETALLE||'').replace(/"/g,'""')}","${a.AUD_IP||''}"`).join('\n');
  const blob = new Blob([header + rows], { type: 'text/csv' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url; link.download = 'audit_log_' + new Date().toISOString().slice(0,10) + '.csv';
  link.click(); URL.revokeObjectURL(url);
}

/* ==========================================
   CHARTS
   ========================================== */
function initCharts(){
  if(typeof Chart==='undefined')return;  // sin la libreria de graficas (CDN caido) el resto del panel sigue
  if(pedidosChart)pedidosChart.destroy();
  if(revenueChart)revenueChart.destroy();
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';

  const renderCharts=(labels,pedData,revData)=>{
    pedidosChart=new Chart(document.getElementById('chartPedidos'),{type:'line',data:{labels:labels,datasets:[{label:_t('common.orders'),data:pedData,borderColor:'#6366f1',backgroundColor:'rgba(99,102,241,0.05)',fill:true,tension:.4,pointRadius:3,pointBackgroundColor:'#6366f1',borderWidth:2}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{color:gridC},ticks:{color:tickC,font:{size:10}}},y:{beginAtZero:true,grid:{color:gridC},ticks:{color:tickC,font:{size:10},precision:0}}}}});
    revenueChart=new Chart(document.getElementById('chartRevenue'),{type:'bar',data:{labels:labels,datasets:[{label:_t('reports.revenue'),data:revData,backgroundColor:'rgba(245,158,11,0.15)',borderColor:'rgba(245,158,11,0.4)',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:tickC,font:{size:10}}},y:{beginAtZero:true,grid:{color:gridC},ticks:{color:tickC,font:{size:10},callback:v=>v>=1000?'$'+(v/1000)+'k':'$'+v}}}}});
  };
  const diaCorto=iso=>{const d=new Date(iso+'T12:00:00');return isNaN(d)?iso:d.toLocaleDateString(_loc(),{weekday:'short',day:'numeric'});};

  apiGet(`/api/dashboard/${HEADERS['X-Emp-Id']}/charts`).then(res=>{
    const d=(res&&res.success&&res.data)||{};
    const labels=(d.labels||[]).map(diaCorto);
    renderCharts(labels.length?labels:['-'],d.pedidos||[0],d.revenue||[0]);
    renderCancelaciones(d);
    renderActividad(d.actividad||[]);
  }).catch(()=>{renderCharts(['-'],[0],[0]);renderActividad([]);});
}

function renderCancelaciones(d){
  if(cancelChart)cancelChart.destroy();
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';
  const meses=(d.cancelaciones_mes||[]);
  const nombres=meses.map(m=>{const x=new Date(m.mes+'-15T12:00:00');return isNaN(x)?m.mes:x.toLocaleDateString(_loc(),{month:'short'});});
  const el=document.getElementById('chartCancelaciones');
  if(el&&typeof Chart!=='undefined')cancelChart=new Chart(el,{type:'bar',data:{labels:nombres,datasets:[{label:_t('ajs.cancelaciones'),data:meses.map(m=>m.total),backgroundColor:'rgba(239,68,68,0.15)',borderColor:'rgba(239,68,68,0.4)',borderWidth:1,borderRadius:4}]},options:{responsive:true,plugins:{legend:{display:false}},scales:{x:{grid:{display:false},ticks:{color:tickC,font:{size:10}}},y:{beginAtZero:true,grid:{color:gridC},ticks:{color:tickC,font:{size:10},precision:0}}}}});
  const r=d.cancelaciones_resumen||{};
  const c=document.getElementById('pol-cancelados-mes');if(c)c.textContent=r.mes||0;
  const p=document.getElementById('pol-penalizaciones');if(p)p.textContent=formatCurrency(r.penalizaciones||0);
}
function initCancelChart(){/* se dibuja con datos reales en initCharts -> renderCancelaciones */}

/* MRR/Usage charts removed - canvas IDs don't exist in HTML */

/* ==========================================
   MAPS
   ========================================== */
function initDashboardMap(){
  if(dashboardMap)return;
  try{
    dashboardMap=L.map('dashboardMap',{zoomControl:false}).setView([19.4326,-99.1332],12);
    const t=getTheme();
    L.tileLayer(t==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png',{attribution:''}).addTo(dashboardMap);
  }catch(e){}
}

function initDashboardMapFromChofres(){
  apiGet(`/api/tracking/live?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(!dashboardMap)return;
    const pts=(res.data||[]).filter(d=>d.TRK_LATITUD!=null&&d.TRK_LONGITUD!=null);
    if(!pts.length){
      // Estado vacio honesto: sin choferes reportando GPS no se inventan posiciones.
      const box=document.getElementById('dashboardMap');
      if(box&&!box.querySelector('.map-empty')){const m=document.createElement('div');m.className='map-empty';m.style.cssText='position:absolute;inset:auto 0 8px 0;text-align:center;font-size:11px;color:var(--text-muted);z-index:500;pointer-events:none;';m.textContent=_t('ajs.ningun_chofer_esta_reportando_gps');box.appendChild(m);}
      return;
    }
    pts.forEach(d=>{
      const lat=Number(d.TRK_LATITUD),lng=Number(d.TRK_LONGITUD);
      const nombre=(d.CHO_NOMBRE||'')+' '+(d.CHO_APELLIDO||'');
      L.circleMarker([lat,lng],{radius:6,color:'#10b981',fillColor:'#10b981',fillOpacity:0.9,weight:2})
        .addTo(dashboardMap)
        .bindPopup('<b>'+escHtml(nombre)+'</b><br>GPS: '+lat.toFixed(4)+', '+lng.toFixed(4)+'<br>Vel: '+window.i18n.formatSpeed(d.TRK_VELOCIDAD||0));
    });
    if(pts.length>1)dashboardMap.fitBounds(L.latLngBounds(pts.map(d=>[Number(d.TRK_LATITUD),Number(d.TRK_LONGITUD)])).pad(0.2));
    else dashboardMap.setView([Number(pts[0].TRK_LATITUD),Number(pts[0].TRK_LONGITUD)],13);
  }).catch(()=>{});
}

// Estado del pedido en el idioma activo (PENDIENTE de la bitacora = recien creado).
function estadoActividad(est){return _estado(est==='PENDIENTE'?'CREADO':est);}
function renderActividad(items){
  const el=document.getElementById('activityFeed');
  if(!el)return;
  if(!items.length){el.innerHTML='<div style="text-align:center;padding:24px;color:var(--text-muted);font-size:12px;">'+_t('ajs.aun_no_hay_actividad_registrada')+'</div>';return;}
  const dot={ENTREGADO:'green',EN_RUTA:'yellow',CANCELADO:'red',NO_ENTREGADO:'red',FALLIDO:'red'};
  el.innerHTML=items.map(a=>{
    const est=String(a.estado||'').toUpperCase();
    const txt=(a.usuario&&a.usuario!=='SYSTEM')?_t('ajs.actividad_pedido_por',{pedido:a.pedido||'',estado:estadoActividad(est),usuario:a.usuario}):_t('ajs.actividad_pedido',{pedido:a.pedido||'',estado:estadoActividad(est)});
    const f=parseFecha(a.fecha);
    return '<div style="display:flex;gap:12px;padding:10px 0;border-bottom:1px solid var(--border-primary);"><div class="activity-dot '+(dot[est]||'')+'"></div><div style="flex:1;"><div style="font-size:12px;font-weight:400;">'+escHtml(txt)+'</div><div style="font-size:10px;color:var(--text-muted);margin-top:2px;">'+escHtml(f?_fmtDateTime(f):'')+'</div></div></div>';
  }).join('');
}
function initActivityFeed(){/* se llena con datos reales en initCharts -> renderActividad */}

/* ==========================================
   ZONAS Y RUTAS
   ========================================== */
let currentServicio='EXPRESS';

function switchServicioTab(serv){
  currentServicio=serv;
  document.querySelectorAll('.servicio-tab').forEach(t=>{
    const isActive=t.getAttribute('data-servicio')===serv;
    t.style.background=isActive?'var(--accent)':'var(--bg-tertiary)';
    t.style.color=isActive?'#fff':'var(--text-secondary)';
    t.style.borderColor=isActive?'var(--accent)':'var(--border-primary)';
    t.classList.toggle('active',isActive);
  });
  document.querySelectorAll('.servicio-panel').forEach(p=>p.style.display='none');
  const panel=document.getElementById('panel-'+serv);
  if(panel)panel.style.display='block';
  calcularEjemploTarifa(serv);
}

function calcularEjemploTarifa(serv){
  const inputs=document.querySelectorAll('.tarifa-input[data-serv="'+serv+'"]');
  const vals={};
  inputs.forEach(inp=>{vals[inp.getAttribute('data-field')]=parseFloat(inp.value)||0;});
  const peso=5,km=10;
  const costo=vals.monto_base+(peso*vals.monto_por_kg)+(km*vals.monto_por_km);
  const total=Math.max(costo,vals.monto_minimo);
  const el=document.getElementById('ejemplo-'+serv);
  if(el)el.textContent=window.i18n.formatCurrency(total);
}

function calcularEjemplo(){
  const peso=parseFloat(document.getElementById('test-peso').value)||1;
  const largo=parseFloat(document.getElementById('test-largo').value)||0;
  const ancho=parseFloat(document.getElementById('test-ancho').value)||0;
  const alto=parseFloat(document.getElementById('test-alto').value)||0;
  const dist=parseFloat(document.getElementById('test-distancia').value)||0;
  const valor=parseFloat(document.getElementById('test-valor').value)||0;
  const inputs=document.querySelectorAll('.tarifa-input[data-serv="'+currentServicio+'"]');
  const vals={};
  inputs.forEach(inp=>{vals[inp.getAttribute('data-field')]=parseFloat(inp.value)||0;});
  const pesoVol=(largo*ancho*alto)/5000;
  const pesoCobrar=Math.max(peso,pesoVol);
  const costoBase=vals.monto_base;
  const costoKg=pesoCobrar*vals.monto_por_kg;
  const costoKm=dist*vals.monto_por_km;
  const m3=(largo*ancho*alto)/1000000;
  const costoVol=(pesoVol>peso)?m3*(vals.monto_por_m3||0):0;
  const subtotal=costoBase+costoKg+costoKm+costoVol;
  const seguro=valor*(vals.seguro_pct||0)/100;
  const total=Math.max(subtotal+seguro,vals.monto_minimo);
  document.getElementById('res-peso-real').textContent=peso+' kg';
  document.getElementById('res-peso-vol').textContent=window.i18n.formatNumber(Math.round(pesoVol*100)/100)+' kg';
  document.getElementById('res-base').textContent=window.i18n.formatCurrency(costoBase);
  document.getElementById('res-peso').textContent=window.i18n.formatCurrency(costoKg);
  document.getElementById('res-km').textContent=window.i18n.formatCurrency(costoKm);
  document.getElementById('res-vol').textContent=window.i18n.formatCurrency(costoVol);
  document.getElementById('res-seguro').textContent=window.i18n.formatCurrency(seguro);
  document.getElementById('res-total').textContent=window.i18n.formatCurrency(total);
  document.getElementById('cotizador-resultado').style.display='block';
}

function guardarNuevaZona(){
  const nombre=document.getElementById('zon-nombre').value.trim();
  if(!nombre){showToast(_t('ajs.nombre_zona_es_requerido'),'error');return;}
  const tarifas=['EXPRESS','ESTANDAR','ECONOMICO'].map(serv=>{
    const inputs=document.querySelectorAll('.tarifa-input[data-serv="'+serv+'"]');
    const vals={};
    inputs.forEach(inp=>{vals[inp.getAttribute('data-field')]=parseFloat(inp.value)||0;});
    vals.servicio=serv;
    // Al editar se manda el id de la tarifa: se actualiza en vez de duplicarla.
    const zEd=(DB_ZONAS||[]).find(z=>String(z.ZON_ID)===String(document.getElementById('modalNuevaZona').getAttribute('data-editing')||''));
    const tEd=zEd&&(zEd.tarifas||[]).find(x=>x.ZTA_SERVICIO===serv);
    if(tEd&&tEd.ZTA_ID)vals.id=tEd.ZTA_ID;
    return vals;
  });
  const payload={
    nombre:nombre,descripcion:document.getElementById('zon-descripcion').value.trim(),
    color:document.getElementById('zon-color').value,
    radio_km:parseFloat(document.getElementById('zon-radio').value)||5,
    centro_lat:parseFloat(document.getElementById('zon-lat').value)||19.4326,
    centro_lng:parseFloat(document.getElementById('zon-lng').value)||-99.1332,
    tarifas:tarifas
  };
  const editingId=document.getElementById('modalNuevaZona').getAttribute('data-editing');
  const isEdit=editingId&&editingId!=='';
  const url=isEdit?'/api/zonas/'+editingId:'/api/zonas';
  const method=isEdit?apiPut:apiPost;
  method(url,payload).then(res=>{
    if(res.success){
      showToast(isEdit?_t('ajs.zona_actualizada'):_t('ajs.zona')+nombre+_t('ajs.creada_3_tarifas'),'success');
      closeModal('modalNuevaZona');resetModalZona();loadZonas();
    }else showToast(_srv(res.error,'ajs.error_guardar_zona'),'error');
  }).catch(()=>showToast(_t('tracking.connection_error'),'error'));
}

function loadZonas(){
  apiGet(`/api/zonas?emp_id=${HEADERS['X-Emp-Id']}`).then(res=>{
    if(res.success){DB_ZONAS=res.data;renderZonasMap();renderZonasList();}
  }).catch(()=>{
    DB_ZONAS=[];renderZonasMap();renderZonasList();
  });
}

function renderZonasMap(){
  if(!rutasMap){
    try{
      rutasMap=L.map('rutasMap').setView([19.4326,-99.1332],12);
      const tileUrl=getTheme()==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png';
      L.tileLayer(tileUrl,{attribution:''}).addTo(rutasMap);
    }catch(e){return;}
  }
  rutasMap.invalidateSize();
  DB_ZONAS.forEach(z=>{
    const lat=parseFloat(z.ZON_CENTRO_LAT)||19.43;
    const lng=parseFloat(z.ZON_CENTRO_LNG)||-99.13;
    const radio=parseFloat(z.ZON_RADIO_KM)||5;
    const color=safeColor(z.ZON_COLOR);
    const tarifaBase=(z.tarifas&&z.tarifas.length>0)?z.tarifas.find(t=>t.ZTA_SERVICIO==='ESTANDAR')||z.tarifas[0]:null;
    const precio=tarifaBase?'$'+parseFloat(tarifaBase.ZTA_MONTO_BASE||0).toFixed(0):'-';
    L.circle([lat,lng],{radius:radio*1000,color:color,fillColor:color,fillOpacity:0.1,weight:2}).addTo(rutasMap).bindPopup('<b>'+escHtml(z.ZON_NOMBRE)+'</b><br>'+_t('ajs.radio')+' '+window.i18n.formatDistance(radio)+'<br>'+_t('ajs.tarifa_base')+' '+precio);
  });
}

function renderZonasList(){
  const container=document.getElementById('zonasList');
  if(!container)return;
  if(DB_ZONAS.length===0){container.innerHTML='<div style="text-align:center;padding:20px;color:var(--text-muted);font-size:12px;">'+_t('ajs.no_hay_zonas_configuradas')+'</div>';return;}
  container.innerHTML=DB_ZONAS.map(z=>{
    const tarifa=(z.tarifas&&z.tarifas.length>0)?z.tarifas.find(t=>t.ZTA_SERVICIO==='ESTANDAR')||z.tarifas[0]:null;
    const precio=tarifa?'$'+parseFloat(tarifa.ZTA_MONTO_BASE||0).toFixed(0):'-';
    const servicios=(z.tarifas||[]).map(t=>'<span style="font-size:9px;padding:2px 6px;border-radius:4px;background:var(--bg-tertiary);border:1px solid var(--border-primary);color:var(--text-muted);">'+escHtml(t.ZTA_SERVICIO)+' $'+parseFloat(t.ZTA_MONTO_BASE||0).toFixed(0)+'</span>').join(' ');
    return '<div style="display:flex;justify-content:space-between;align-items:center;padding:12px 0;border-bottom:1px solid var(--border-primary);">'+
      '<div style="display:flex;align-items:center;gap:10px;flex:1;min-width:0;">'+
        '<div style="width:10px;height:10px;border-radius:50%;background:'+safeColor(z.ZON_COLOR)+';flex-shrink:0;"></div>'+
        '<div style="min-width:0;">'+
          '<div style="font-size:12px;font-weight:500;">'+escHtml(z.ZON_NOMBRE)+'</div>'+
          '<div style="font-size:10px;color:var(--text-muted);">'+_t('ajs.radio')+' '+escHtml(window.i18n.formatDistance(z.ZON_RADIO_KM))+'</div>'+
          '<div style="margin-top:4px;display:flex;gap:4px;flex-wrap:wrap;">'+servicios+'</div>'+
        '</div>'+
      '</div>'+
      '<div style="text-align:right;display:flex;align-items:center;gap:12px;">'+
        '<div><div style="font-size:14px;font-weight:600;color:var(--text-primary);">'+precio+'</div><div style="font-size:9px;color:var(--text-muted);">'+_t('ajs.base_envio')+'</div></div>'+
        '<div style="display:flex;gap:4px;">'+
          '<button class="btn btn-ghost btn-sm" onclick="editarZona('+Number(z.ZON_ID)+')" title="'+_t('common.edit')+'" style="padding:4px 8px;"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
          '<button class="btn btn-ghost btn-sm" onclick="eliminarZona('+Number(z.ZON_ID)+','+jsArg(z.ZON_NOMBRE)+')" title="'+_t('common.delete')+'" style="padding:4px 8px;color:var(--danger,#ef4444);"><i class="fas fa-trash" style="font-size:10px;"></i></button>'+
        '</div>'+
      '</div></div>';
  }).join('');
}

function editarZona(zonId){
  const zona=DB_ZONAS.find(z=>z.ZON_ID==zonId);
  if(!zona){showToast(_t('ajs.zona_no_encontrada'),'error');return;}
  document.getElementById('zon-nombre').value=zona.ZON_NOMBRE||'';
  document.getElementById('zon-descripcion').value=zona.ZON_DESCRIPCION||'';
  document.getElementById('zon-color').value=zona.ZON_COLOR||'#6366f1';
  document.getElementById('zon-color-hex').textContent=zona.ZON_COLOR||'#6366f1';
  ['EXPRESS','ESTANDAR','ECONOMICO'].forEach(serv=>{
    const t=(zona.tarifas||[]).find(x=>x.ZTA_SERVICIO===serv);
    // Las filas vienen como ZTA_MONTO_BASE...; antes se buscaba "monto_base" y
    // el formulario de edicion nunca mostraba lo guardado.
    document.querySelectorAll('.tarifa-input[data-serv="'+serv+'"]').forEach(inp=>{
      const field=inp.getAttribute('data-field');
      const v=t?(t['ZTA_'+field.toUpperCase()]!==undefined?t['ZTA_'+field.toUpperCase()]:t[field]):undefined;
      if(v!==undefined&&v!==null)inp.value=v;
    });
    calcularEjemploTarifa(serv);
  });
  document.getElementById('modalNuevaZona').setAttribute('data-editing',zonId);
  const hdr=document.querySelector('#modalNuevaZona .modal-header h3');
  if(hdr)hdr.innerHTML='<i class="fas fa-edit" style="margin-right:8px;color:var(--accent);"></i> '+_t('ajs.editar_zona')+' '+escHtml(zona.ZON_NOMBRE);
  const btn=document.querySelector('#modalNuevaZona .modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('ajs.actualizar_zona')+'';
  switchServicioTab('EXPRESS');
  openModal('modalNuevaZona');
  setTimeout(()=>{
    initZonaPickerMap();
    const lat=parseFloat(zona.ZON_CENTRO_LAT)||19.4326;
    const lng=parseFloat(zona.ZON_CENTRO_LNG)||-99.1332;
    const radio=parseFloat(zona.ZON_RADIO_KM)||5;
    zonaPickerMap.setView([lat,lng],15);
    zonaPickerMarker.setLatLng([lat,lng]);
    actualizarCirculoZona(lat,lng,radio);
    actualizarUbicacionZona(lat,lng);
  },300);
}

function eliminarZona(zonId,nombre){
  if(!confirm(_t('ajs.eliminar_zona')+nombre+_t('ajs.se_eliminaran_todas_sus_tarifas')))return;
  apiDelete('/api/zonas/'+zonId).then(res=>{
    if(res.success){showToast(_t('ajs.zona')+nombre+'" eliminada','success');loadZonas();}
    else showToast(_srv(res.error,'ajs.error_eliminar'),'error');
  }).catch(()=>showToast(_t('tracking.connection_error'),'error'));
}

function resetModalZona(){
  document.getElementById('modalNuevaZona').removeAttribute('data-editing');
  const hdr=document.querySelector('#modalNuevaZona .modal-header h3');
  if(hdr)hdr.innerHTML='<i class="fas fa-map-marked-alt" style="margin-right:8px;color:var(--accent);"></i> '+_t('ajs.nueva_zona_cobertura')+'';
  const btn=document.querySelector('#modalNuevaZona .modal-footer .btn-primary');
  if(btn)btn.innerHTML='<i class="fas fa-save" style="font-size:10px;"></i> '+_t('ajs.guardar_zona')+'';
  document.getElementById('zon-nombre').value='';
  document.getElementById('zon-descripcion').value='';
  document.getElementById('zon-color').value='#6366f1';
  document.getElementById('zon-color-hex').textContent='#6366f1';
  document.getElementById('zon-direccion').value='';
  document.getElementById('zon-direccion-resultado').style.display='none';
  document.getElementById('zon-lat').value=19.4326;
  document.getElementById('zon-lng').value=-99.1332;
  document.getElementById('zon-radio').value=5;
  ['EXPRESS','ESTANDAR','ECONOMICO'].forEach(serv=>calcularEjemploTarifa(serv));
  switchServicioTab('EXPRESS');
  setTimeout(()=>{
    initZonaPickerMap();
    if(zonaPickerMap&&zonaPickerMarker){
      zonaPickerMap.setView([19.4326,-99.1332],12);
      zonaPickerMarker.setLatLng([19.4326,-99.1332]);
      actualizarCirculoZona(19.4326,-99.1332,5);
    }
  },200);
}

function initRutasMap(){loadZonas();}

/* ==========================================
   MAPA PICKER (Buscador de direccion)
   ========================================== */
let zonaPickerMap=null,zonaPickerMarker=null,zonaPickerCircle=null;

function initZonaPickerMap(){
  if(zonaPickerMap){zonaPickerMap.invalidateSize();return;}
  try{
    const isDark=getTheme()==='dark';
    const tileUrl=isDark?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png';
    zonaPickerMap=L.map('zon-map-picker',{zoomControl:false}).setView([19.4326,-99.1332],12);
    L.tileLayer(tileUrl,{attribution:''}).addTo(zonaPickerMap);
    L.control.zoom({position:'topright'}).addTo(zonaPickerMap);
    zonaPickerMarker=L.marker([19.4326,-99.1332],{draggable:true}).addTo(zonaPickerMap);
    const radio=parseFloat(document.getElementById('zon-radio').value)||5;
    zonaPickerCircle=L.circle([19.4326,-99.1332],{radius:radio*1000,color:'#6366f1',fillColor:'#6366f1',fillOpacity:0.08,weight:2,dashArray:'5,5'}).addTo(zonaPickerMap);
    zonaPickerMarker.on('dragend',e=>{const pos=e.target.getLatLng();actualizarUbicacionZona(pos.lat,pos.lng);});
    zonaPickerMap.on('click',e=>{zonaPickerMarker.setLatLng(e.latlng);actualizarUbicacionZona(e.latlng.lat,e.latlng.lng);});
    document.getElementById('zon-radio').addEventListener('input',function(){if(zonaPickerMarker){const pos=zonaPickerMarker.getLatLng();actualizarCirculoZona(pos.lat,pos.lng,parseFloat(this.value)||5);}});
  }catch(e){console.warn('Map picker error:',e);}
}

function actualizarUbicacionZona(lat,lng){
  document.getElementById('zon-lat').value=lat.toFixed(6);
  document.getElementById('zon-lng').value=lng.toFixed(6);
  const radio=parseFloat(document.getElementById('zon-radio').value)||5;
  actualizarCirculoZona(lat,lng,radio);
  const color=document.getElementById('zon-color').value||'#6366f1';
  if(zonaPickerMarker){
    zonaPickerMarker.setIcon(L.divIcon({className:'',html:'<div style="width:24px;height:24px;background:'+color+';border:3px solid #fff;border-radius:50%;box-shadow:0 2px 6px rgba(0,0,0,0.4);"></div>',iconSize:[24,24],iconAnchor:[12,12]}));
  }
  reverseGeocode(lat,lng);
}

function actualizarCirculoZona(lat,lng,radio){if(zonaPickerCircle){zonaPickerCircle.setLatLng([lat,lng]);zonaPickerCircle.setRadius(radio*1000);}}

function reverseGeocode(lat,lng){
  const el=document.getElementById('zon-direccion-resultado');
  fetch('https://nominatim.openstreetmap.org/reverse?format=json&lat='+lat+'&lon='+lng+'&addressdetails=1&accept-language=es',{headers:{'User-Agent':'LastMilePlatform/1.0'}})
  .then(r=>r.json()).then(data=>{if(data.display_name){el.textContent=data.display_name;el.style.display='block';el.style.color='var(--accent)';}}).catch(()=>{});
}

function buscarDireccion(){
  const query=document.getElementById('zon-direccion').value.trim();
  if(!query){showToast(_t('ajs.escribe_direccion_buscar'),'error');return;}
  fetch('https://nominatim.openstreetmap.org/search?format=json&q='+encodeURIComponent(query)+'&limit=1&accept-language=es',{headers:{'User-Agent':'LastMilePlatform/1.0'}})
  .then(r=>r.json()).then(results=>{
    if(results.length===0){showToast(_t('ajs.direccion_no_encontrada_intenta_mas'),'error');return;}
    const r=results[0];const lat=parseFloat(r.lat);const lng=parseFloat(r.lon);
    zonaPickerMap.setView([lat,lng],15);zonaPickerMarker.setLatLng([lat,lng]);
    actualizarUbicacionZona(lat,lng);
    document.getElementById('zon-direccion-resultado').textContent=r.display_name;
    document.getElementById('zon-direccion-resultado').style.display='block';
    showToast(_t('ajs.direccion_encontrada'),'success');
  }).catch(()=>showToast(_t('ajs.error_buscar_direccion'),'error'));
}

/* ==========================================
   REFRESH ALL
   ========================================== */
function refreshData(){
  showToast(_t('ajs.actualizando_datos'),'info');
  setTimeout(()=>{
    loadDashboard();renderPedidos();renderChoferes();renderVehiculos();
    renderClientes();soloMexico(()=>{renderCFDI();renderCartaPorte();renderEmpresaFiscal();renderFolios();});renderPagos();loadBilling();renderUsuarios();renderAudit();cargarSucursales();
    renderReferidos();loadNotifications();
    showToast(_t('ajs.datos_actualizados'),'success');
  },800);
}

/* ==========================================
   REFERIDOS
   ========================================== */
async function renderReferidos(){
  try{
    const res=await fetch(API_BASE+'/api/referrals/stats',{headers:HEADERS});
    const data=await res.json();
    if(!data.success) return;
    document.getElementById('refMyCode').value=data.referral_code||'';
    document.getElementById('refMyLink').value=window.location.origin+'/register?ref='+(data.referral_code||'');
    document.getElementById('refTotalReferrals').textContent=data.total_referrals||0;
    document.getElementById('refActiveReferrals').textContent=data.active_referrals||0;
    const tbody=document.getElementById('refTableBody');
    if(!data.referrals||data.referrals.length===0){
      tbody.innerHTML='<tr><td colspan="4" style="text-align:center;padding:24px;color:var(--text-muted);font-size:13px;">'+_t('ajs.aun_no_tienes_referidos_comparte')+'</td></tr>';
      return;
    }
    tbody.innerHTML=data.referrals.map(r=>`<tr style="border-bottom:1px solid var(--border-primary);">
      <td style="padding:10px 12px;font-size:13px;">${escHtml(r.REFREFERRED_NAME||'N/A')}</td>
      <td style="padding:10px 12px;font-size:12px;color:var(--text-muted);">${escHtml(r.REFREFERRED_EMAIL||'N/A')}</td>
      <td style="padding:10px 12px;font-size:12px;color:var(--text-muted);">${_fmtDate(r.REF_FECHA)}</td>
      <td style="padding:10px 12px;"><span style="padding:3px 10px;border-radius:12px;font-size:11px;font-weight:500;background:${r.REF_STATUS==='ACTIVE'?'var(--success-bg)':'var(--danger-bg)'};color:${r.REF_STATUS==='ACTIVE'?'var(--success)':'var(--danger)'};">${r.REF_STATUS==='ACTIVE'?_t('tenant.status_activo'):_t('tenant.status_inactivo')}</span></td>
    </tr>`).join('');
  }catch(e){console.error('Error loading referrals:',e);}
}
function copyRefCode(){navigator.clipboard.writeText(document.getElementById('refMyCode').value).then(()=>showToast(_t('ajs.codigo_copiado'),'success'));}
function copyRefLink(){navigator.clipboard.writeText(document.getElementById('refMyLink').value).then(()=>showToast(_t('ajs.link_copiado'),'success'));}

/* ==========================================
   INIT
   ========================================== */
window.addEventListener('load',()=>{
  loadDashboard();renderPedidos();renderChoferes();renderVehiculos();
  renderClientes();soloMexico(()=>{renderCFDI();renderCartaPorte();renderEmpresaFiscal();renderFolios();});renderPagos();loadBilling();renderUsuarios();renderAudit();cargarSucursales();
  renderReferidos();
  initCharts();initCancelChart();initActivityFeed();loadNotifications();
  setTimeout(()=>{initDashboardMap();initDashboardMapFromChofres();},500);
});

/* Theme toggle */
function toggleTheme(){ThemeManager.toggle();const icon=document.getElementById('theme-icon');if(icon)icon.className=getTheme()==='dark'?'fas fa-sun':'fas fa-moon'}

/* Re-render charts + maps on theme change */
window.addEventListener('themechange',()=>{
  const t=getTheme();
  const gridC=t==='dark'?'rgba(26,26,34,0.8)':'rgba(200,200,210,0.3)';
  const tickC=t==='dark'?'#4a4a5a':'#6b7280';
  if(pedidosChart){pedidosChart.options.scales.x.grid.color=gridC;pedidosChart.options.scales.y.grid.color=gridC;pedidosChart.options.scales.x.ticks.color=tickC;pedidosChart.options.scales.y.ticks.color=tickC;pedidosChart.update()}
  if(revenueChart){revenueChart.options.scales.x.grid.color=gridC;revenueChart.options.scales.y.grid.color=gridC;revenueChart.options.scales.x.ticks.color=tickC;revenueChart.options.scales.y.ticks.color=tickC;revenueChart.update()}
  if(dashboardMap){dashboardMap.eachLayer(l=>{if(l._url)l.setUrl(t==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png')})}
  if(rutasMap){rutasMap.eachLayer(l=>{if(l._url)l.setUrl(t==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png')})}
});

/* Color picker + tarifa input listeners */
document.addEventListener('DOMContentLoaded',()=>{
  const colorInput=document.getElementById('zon-color');
  if(colorInput){
    colorInput.addEventListener('input',()=>{
      const hex=document.getElementById('zon-color-hex');
      if(hex)hex.textContent=colorInput.value;
      const color=colorInput.value;
      if(zonaPickerMarker&&zonaPickerMap){
        zonaPickerMarker.setIcon(L.divIcon({className:'',html:'<div style="width:24px;height:24px;background:'+color+';border:3px solid #fff;border-radius:50%;box-shadow:0 2px 6px rgba(0,0,0,0.4);"></div>',iconSize:[24,24],iconAnchor:[12,12]}));
      }
      if(zonaPickerCircle)zonaPickerCircle.setStyle({color:color,fillColor:color});
    });
  }
  document.querySelectorAll('.tarifa-input').forEach(inp=>{
    inp.addEventListener('input',()=>{calcularEjemploTarifa(inp.getAttribute('data-serv'));});
  });
  const dirInput=document.getElementById('zon-direccion');
  if(dirInput){dirInput.addEventListener('keydown',e=>{if(e.key==='Enter'){e.preventDefault();buscarDireccion();}});}
  // Close modal on overlay click
  document.querySelectorAll('.modal-overlay').forEach(overlay=>{
    overlay.addEventListener('click',e=>{
      if(e.target===overlay){
        overlay.classList.remove('show');
        if(overlay.id==='modalNuevaZona')resetModalZona();
      }
  });
});
});

/* ==========================================
   NOTIFICATIONS
   ========================================== */
function toggleNotifDropdown(){
  const dd=document.getElementById('notif-dropdown');
  if(dd.style.display==='none'){dd.style.display='block';loadNotifications();}
  else dd.style.display='none';
}
document.addEventListener('click',e=>{
  const bell=document.getElementById('notif-bell');
  const dd=document.getElementById('notif-dropdown');
  if(bell&&dd&&!bell.contains(e.target))dd.style.display='none';
});

async function loadNotifications(){
  const list=document.getElementById('notif-list');
  const empty=document.getElementById('notif-empty');
  if(!list)return;
  list.innerHTML='<div style="padding:16px;text-align:center;font-size:12px;color:var(--text-muted);">'+_t('common.loading')+'</div>';
  empty.style.display='none';
  const notifs=[];
  try{
    const [statsRes,pagosRes,chofRes]=await Promise.all([
      apiFetch('/api/pedidos/estadisticas'),
      apiFetch('/api/pagos/resumen'),
      apiFetch('/api/choferes')
    ]);
    if(statsRes&&statsRes.data){
      const d=statsRes.data;
      if(d.pendientes>0)notifs.push({icon:'fa-box',color:'var(--warning)',text:d.pendientes+' '+_t('ajs.pedidos_pendientes')+'',section:'pedidos'});
      if(d.cancelados>0)notifs.push({icon:'fa-times-circle',color:'var(--danger)',text:d.cancelados+' '+_t('ajs.pedidos_cancelados')+'',section:'pedidos'});
    }
    if(pagosRes&&pagosRes.data){
      const pend=pagosRes.data.filter(p=>(p.TRP_ESTATUS||p.PAG_ESTADO||'').toUpperCase()==='PENDIENTE');
      if(pend.length>0)notifs.push({icon:'fa-dollar-sign',color:'var(--warning)',text:pend.length+' '+_t('ajs.pagos_pendientes_cobro')+'',section:'pagos'});
    }
    if(chofRes&&chofRes.data){
      const inact=chofRes.data.filter(c=>(c.CHO_ESTATUS||'').toUpperCase()==='INACTIVO');
      if(inact.length>0)notifs.push({icon:'fa-user-xmark',color:'var(--danger)',text:inact.length+' '+_t('ajs.choferes_inactivos')+'',section:_t('nav.drivers')});
    }
  }catch(e){console.warn('notif error',e);}

  const countEl=document.getElementById('notif-count');
  if(notifs.length>0){
    countEl.style.display='flex';
    countEl.textContent=notifs.length;
    list.innerHTML=notifs.map(n=>'<div class="notif-item" onclick="event.stopPropagation();document.getElementById(\'notif-dropdown\').style.display=\'none\';document.querySelector(\'[data-section='+n.section+']\').click();" style="padding:10px 16px;display:flex;align-items:center;gap:10px;cursor:pointer;border-bottom:1px solid var(--border-primary);transition:background 0.15s;font-size:12px;"><i class="fas '+n.icon+'" style="color:'+n.color+';font-size:13px;width:18px;text-align:center;"></i><span>'+n.text+'</span></div>').join('');
    list.querySelectorAll('.notif-item').forEach(el=>el.addEventListener('mouseenter',()=>el.style.background='var(--bg-card-hover)'));
    list.querySelectorAll('.notif-item').forEach(el=>el.addEventListener('mouseleave',()=>el.style.background=''));
    empty.style.display='none';
  }else{
    countEl.style.display='none';
    list.innerHTML='';
    empty.style.display='block';
  }
}

async function apiFetch(endpoint){
  try{
    const resp=await fetch(API_BASE+endpoint,{headers:HEADERS});
    if(!resp.ok)return null;
    return await resp.json();
  }catch(e){return null;}
}

function refreshNotifications(){loadNotifications();}

/* ============================================
   MULTI-COUNTRY ANALYTICS
   ============================================ */
async function loadMultiCountryAnalytics(){
  try{
    const r=await apiGet('/api/analytics/multi-country');
    if(!r||!r.success)return;
    const d=r.data;
    const mcT=document.getElementById('mc-tenants');
    if(d.scope==='tenant'){
      // Un tenant solo ve SUS numeros: en lugar de "Tenants Totales" (dato global
      // de la plataforma) la tarjeta muestra los pedidos de su empresa.
      mcT.textContent=d.total_orders||0;
      if(mcT.nextElementSibling)mcT.nextElementSibling.textContent=_t('ajs.pedidos_empresa')+(d.tenant_country?' ('+d.tenant_country+')':'');
    }else{
      mcT.textContent=d.total_tenants||0;
    }
    document.getElementById('mc-countries').textContent=(d.countries_supported||[]).length;
    const totalDocs=(d.fiscal_documents||[]).reduce((s,x)=>s+x.count,0);
    document.getElementById('mc-docs').textContent=totalDocs;
    const totalMethods=(d.payment_methods||[]).reduce((s,x)=>s+x.methods,0);
    document.getElementById('mc-methods').textContent=totalMethods;
    const fiscalGrid=document.getElementById('mc-fiscal-grid');
    if(fiscalGrid&&(d.fiscal_configured||[]).length){
      const flags={MX:'🇲🇽',BR:'🇧🇷',CO:'🇨🇴',AR:'🇦🇷',CL:'🇨🇱',PE:'🇵🇪',UY:'🇺🇾',EC:'🇪🇨'};
      fiscalGrid.innerHTML=d.fiscal_configured.map(x=>`<div style="padding:6px 12px;border-radius:8px;background:var(--accent-bg);font-size:12px;"><strong>${flags[x.country]||''} ${escHtml(x.country)}</strong> <span style="color:var(--text-muted);">${Number(x.tenants)||0} tenant(s)</span></div>`).join('');
    }else if(fiscalGrid){
      fiscalGrid.innerHTML='<span style="font-size:12px;color:var(--text-muted);">'+_t('ajs.aun_no_hay_configuracion_fiscal')+'</span>';
    }
    const payGrid=document.getElementById('mc-payment-grid');
    if(payGrid&&(d.payment_methods||[]).length){
      const flags={MX:'🇲🇽',BR:'🇧🇷',CO:'🇨🇴',AR:'🇦🇷',CL:'🇨🇱',PE:'🇵🇪',UY:'🇺🇾',EC:'🇪🇨'};
      payGrid.innerHTML=d.payment_methods.map(x=>`<div style="padding:6px 12px;border-radius:8px;background:var(--success-bg);font-size:12px;"><strong>${flags[x.country]||''} ${escHtml(x.country)}</strong> <span style="color:var(--text-muted);">${Number(x.methods)||0} metodo(s)</span></div>`).join('');
    }else if(payGrid){
      payGrid.innerHTML='<span style="font-size:12px;color:var(--text-muted);">'+_t('ajs.sin_metodos_pago_configurados')+'</span>';
    }
  }catch(e){console.error('Multi-country analytics:',e);}
}
document.addEventListener('DOMContentLoaded',()=>{loadMultiCountryAnalytics();});

/* ==========================================
   WEBSOCKET GPS - Admin real-time tracking
   ========================================== */
let adminWs = null;
let adminWsMarkers = {};

function connectAdminWS() {
  try {
    const API_BASE = window.location.origin;
    adminWs = io(API_BASE, { transports: ['websocket', 'polling'], reconnection: true, auth: { token: LMAuth.getToken() || '' } });
    adminWs.on('connect', () => {
      adminWs.emit('subscribe', { emp_id: Number(HEADERS['X-Emp-Id']) || 1 });
      console.log('[WS-ADMIN] Connected');
    });
    adminWs.on('driver_location', (data) => {
      if (!dashboardMap) return;
      const id = 'admin_driver_' + data.choId;
      if (adminWsMarkers[id]) {
        adminWsMarkers[id].setLatLng([data.lat, data.lng]);
        adminWsMarkers[id].setPopupContent(
          '<b>' + escHtml(data.nombre) + ' ' + escHtml(data.apellido || '') + '</b><br>' +
          'GPS: ' + data.lat.toFixed(4) + ', ' + data.lng.toFixed(4) + '<br>' +
          'Vel: ' + window.i18n.formatSpeed(data.speed) + '<br>Bat: ' + data.battery + '%'
        );
      } else {
        const marker = L.circleMarker([data.lat, data.lng], {
          radius: 6, color: '#10b981', fillColor: '#10b981', fillOpacity: 0.9, weight: 2
        }).addTo(dashboardMap);
        marker.bindPopup('<b>'+escHtml(data.nombre||'')+' '+escHtml(data.apellido||'')+'</b>');
        adminWsMarkers[id] = marker;
      }
    });
    adminWs.on('disconnect', () => { console.log('[WS-ADMIN] Disconnected'); });
  } catch (e) { console.warn('[WS-ADMIN] Error:', e); }
}

setTimeout(() => { connectAdminWS(); }, 1000);

/* ==========================================
   SUPPORT TICKETS
   ========================================== */
async function loadTickets() {
  try {
    const r = await fetch(API_BASE + '/api/tickets', { headers: HEADERS });
    const data = await r.json();
    if (!data.success) return;
    const tbody = document.getElementById('ticketsTableBody');
    const tickets = data.tickets || [];

    // Update KPIs
    const abiertos = tickets.filter(t => t.TICKET_ESTADO === 'ABIERTO').length;
    const proceso = tickets.filter(t => t.TICKET_ESTADO === 'EN_PROCESO').length;
    const resueltos = tickets.filter(t => t.TICKET_ESTADO === 'RESUELTO' || t.TICKET_ESTADO === 'CERRADO').length;
    const kpiAbiertos = document.getElementById('tickets-abiertos');
    const kpiProceso = document.getElementById('tickets-proceso');
    const kpiResueltos = document.getElementById('tickets-resueltos');
    if (kpiAbiertos) kpiAbiertos.textContent = abiertos;
    if (kpiProceso) kpiProceso.textContent = proceso;
    if (kpiResueltos) kpiResueltos.textContent = resueltos;

    if (!tbody) return;
    if (tickets.length === 0) {
      tbody.innerHTML = '<tr><td colspan="8" style="text-align:center;padding:24px;color:var(--text-muted);">'+_t('ajs.no_hay_tickets')+'</td></tr>';
      return;
    }
    const prioridadColors = { ALTA: 'var(--danger)', MEDIA: 'var(--warning)', BAJA: 'var(--success)' };
    const estadoColors = { ABIERTO: 'var(--danger)', EN_PROCESO: 'var(--warning)', RESUELTO: 'var(--success)', CERRADO: 'var(--text-muted)' };
    tbody.innerHTML = tickets.map(t => `
      <tr>
        <td style="font-size:11px;font-weight:600;">${escHtml(t.TICKET_NUM || t.TICKET_ID)}</td>
        <td style="font-size:11px;">${escHtml(t.TICKET_ASUNTO || '')}</td>
        <td style="font-size:11px;">${escHtml(window.i18n.estado(t.TICKET_CATEGORIA || ''))}</td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'}22;color:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'};">${escHtml(window.i18n.estado(t.TICKET_PRIORIDAD || ''))}</span></td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'}22;color:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'};">${escHtml(window.i18n.estado(t.TICKET_ESTADO || ''))}</span></td>
        <td style="font-size:11px;">${escHtml(t.TICKET_ASIGNADO_A || '-')}</td>
        <td style="font-size:10px;color:var(--text-muted);">${t.TICKET_FECHA_CREACION ? _fmtDate(t.TICKET_FECHA_CREACION) : ''}</td>
        <td><button class="btn btn-ghost btn-sm" onclick="viewTicket(${Number(t.TICKET_ID)})" style="font-size:10px;"><i class="fas fa-eye"></i></button></td>
      </tr>
    `).join('');
  } catch(e) { console.warn('Tickets load error:', e); }
}

async function viewTicket(id) {
  try {
    const r = await fetch(API_BASE + '/api/tickets/' + id, { headers: HEADERS });
    const data = await r.json();
    if (!data.success) return;
    const t = data.ticket;
    alert(`${_t('ajs.ticket')} ${t.TICKET_NUM}${_t('ayuda.asunto')} ${t.TICKET_ASUNTO}${_t('common.status')} ${t.TICKET_ESTADO}${_t('common.priority')} ${t.TICKET_PRIORIDAD}${_t('tenant.th_descripcion')} ${t.TICKET_DESCRIPCION || '-'}${_t('ajs.respuesta')} ${t.TICKET_RESPUESTA || '-'}`);
  } catch(e) { console.warn('Ticket detail error:', e); }
}

async function createTicket() {
  const asunto = document.getElementById('ticket-asunto')?.value;
  const desc = document.getElementById('ticket-descripcion')?.value || '';
  const prioridad = document.getElementById('ticket-prioridad')?.value || 'MEDIA';
  const categoria = document.getElementById('ticket-categoria')?.value || 'GENERAL';
  if (!asunto) return alert(_t('ajs.asunto_requerido'));
  try {
    const r = await fetch(API_BASE + '/api/tickets', {
      method: 'POST', headers: HEADERS,
      body: JSON.stringify({ asunto, descripcion: desc, prioridad, categoria })
    });
    const data = await r.json();
    if (data.success) {
      if (typeof showToast === 'function') showToast(_t('ajs.ticket_creado', { num: data.ticket_num }), 'success');
      loadTickets();
      if (typeof closeModal === 'function') closeModal('modalNuevoTicket');
    } else showToast(_srv(data.error, 'ajs.error_guardar'), 'error');
  } catch(e) { showToast(_t('ajs.error_red'), 'error'); }
}

document.addEventListener('DOMContentLoaded', () => { setTimeout(loadTickets, 500); });

/* ==========================================
   CONFIG DEL TENANT (por data-cfg, no por posicion)
   ========================================== */
function leerCampoCfg(el){
  if(el.classList.contains('toggle'))return el.classList.contains('active');
  if(el.type==='number')return el.value===''?null:Number(el.value);
  return el.value;
}
function ponerCampoCfg(el,v){
  if(v===undefined||v===null)return;
  if(el.classList.contains('toggle'))el.classList.toggle('active',!!v);
  else el.value=v;
}
async function saveAdminConfig() {
  const config={};
  document.querySelectorAll('#section-config [data-cfg]').forEach(el=>{config[el.getAttribute('data-cfg')]=leerCampoCfg(el);});
  const result = await apiPost('/api/tenant/config', config);
  // El idioma de la empresa (12 idiomas) se guarda donde lo leen correos,
  // facturas impresas y avisos: EMPRESAS.EMP_IDIOMA.
  if (result && result.success && config.idioma) {
    const r2 = await apiPut('/api/empresa/idioma', {idioma: config.idioma});
    if (!r2 || !r2.success) { showToast(_srv(r2&&r2.error, 'ajs.error_guardar'), 'error'); return; }
  }
  if (result && result.success) showToast(_t('ajs.configuracion_guardada'), 'success');
  else showToast(_srv(result&&result.error, 'ajs.error_guardar'), 'error');
}

let TENANT_CFG={};
async function loadAdminConfig() {
  try {
    const res = await fetch(API_BASE + '/api/tenant/config', { headers: HEADERS });
    if (!res.ok) return;
    const body = await res.json();
    TENANT_CFG = (body && body.data) || {};
    document.querySelectorAll('#section-config [data-cfg]').forEach(el=>ponerCampoCfg(el,TENANT_CFG[el.getAttribute('data-cfg')]));
    apiGet('/api/empresa/idioma').then(r=>{const sel=document.querySelector('#section-config [data-cfg="idioma"]');if(sel&&r&&r.success&&r.idioma)sel.value=r.idioma;});
    const can=TENANT_CFG.notif_canales||{}, ev=TENANT_CFG.notif_eventos||{};
    document.querySelectorAll('[data-notif]').forEach(el=>{
      const [tipo,k]=el.getAttribute('data-notif').split(':');
      const src=tipo==='canal'?can:ev;
      if(k in src)el.classList.toggle('active',!!src[k]);
    });
    loadPoliticaCancelacion();
  } catch(e) { /* sin config guardada se quedan los valores por defecto */ }
}
document.addEventListener('DOMContentLoaded', loadAdminConfig);

/* ==========================================
   PAGOS: COBRO OXXO/SPEI Y CONCILIACION BANCARIA (w5)
   Bloque independiente: no toca renderPagos() ni el resto del panel.
   ========================================== */
function abrirCobroPedido(){
  ['cobroPedidoId'].forEach(i=>{const e=document.getElementById(i);if(e)e.value='';});
  const out=document.getElementById('cobroResultado');if(out)out.innerHTML='';
  openModal('modalCobroPedido');
}
function generarCobroPedido(){
  const ped=parseInt(document.getElementById('cobroPedidoId').value,10);
  const metodo=document.getElementById('cobroMetodo').value;
  const out=document.getElementById('cobroResultado');
  if(!ped){showToast(_t('ajs.captura_numero_id_pedido'),'error');return;}
  out.innerHTML='<div style="color:var(--text-muted);font-size:12px;">'+_t('ajs.generando_stripe')+'</div>';
  apiPost('/api/pedidos/'+ped+'/pago/'+metodo,{}).then(res=>{
    if(!res.success){out.innerHTML='<div style="color:var(--danger);font-size:13px;">'+escHtml(_srv(res.error,'ajs.no_se_pudo_generar'))+'</div>';return;}
    let h='<div class="card" style="padding:14px;font-size:13px;line-height:1.9;">';
    h+='<div><strong>'+_t('billing.amount')+'</strong> '+cfdiMoney(res.monto)+' MXN'+(res.reutilizada?' <span class="badge badge-info">'+_t('ajs.referencia_vigente')+'</span>':'')+'</div>';
    if(res.tipo==='OXXO'){
      h+='<div><strong>'+_t('ajs.referencia_oxxo')+'</strong> <span style="font-family:monospace;">'+escHtml(res.referencia)+'</span></div>';
      if(res.expira)h+='<div><strong>'+_t('ajs.vence')+'</strong> '+escHtml(_fmtDateTime(new Date(res.expira*1000)))+'</div>';
      if(res.voucher_url&&/^https:\/\//.test(res.voucher_url))h+='<div><a href="'+escHtml(res.voucher_url)+'" target="_blank" rel="noopener">'+_t('ajs.abrir_ficha_pago')+'</a></div>';
    }else{
      h+='<div><strong>CLABE:</strong> <span style="font-family:monospace;">'+escHtml(res.clabe||'-')+'</span> ('+escHtml(res.banco||'')+')</div>';
      h+='<div><strong>'+_t('billing.reference')+'</strong> <span style="font-family:monospace;">'+escHtml(res.referencia||'-')+'</span></div>';
      if(res.instrucciones_url&&/^https:\/\//.test(res.instrucciones_url))h+='<div><a href="'+escHtml(res.instrucciones_url)+'" target="_blank" rel="noopener">'+_t('ajs.ver_instrucciones')+'</a></div>';
    }
    h+='<div style="color:var(--text-muted);font-size:11px;">'+_t('ajs.pago_se_confirma_solo_cuando')+'</div></div>';
    out.innerHTML=h;
    if(typeof renderPagos==='function')renderPagos();
  });
}
function abrirConciliacion(){
  const f=document.getElementById('concArchivo');if(f)f.value='';
  const r=document.getElementById('concResultados');if(r)r.innerHTML='';
  openModal('modalConciliacion');
}
function subirEstadoCuenta(){
  const f=document.getElementById('concArchivo');
  if(!f||!f.files||!f.files[0]){showToast(_t('ajs.selecciona_archivo_csv_banco'),'error');return;}
  const cols={};
  [['fecha','concColFecha'],['monto','concColMonto'],['referencia','concColRef'],['concepto','concColConcepto']].forEach(([k,id])=>{const v=(document.getElementById(id).value||'').trim();if(v)cols[k]=v;});
  const fd=new FormData();
  fd.append('archivo',f.files[0]);
  fd.append('columnas',JSON.stringify(cols));
  const ff=(document.getElementById('concFormatoFecha').value||'').trim();if(ff)fd.append('formato_fecha',ff);
  const out=document.getElementById('concResultados');
  out.innerHTML='<div style="color:var(--text-muted);font-size:12px;">'+escHtml(_t('conc.conciliando'))+'</div>';
  fetch(API_BASE+'/api/pagos/conciliacion/estado-cuenta',{method:'POST',body:fd}).then(r=>r.json()).then(res=>{
    if(!res.success){out.innerHTML='<div style="color:var(--danger);font-size:13px;">'+escHtml(_srv(res.error,'common.error'))+'</div>';return;}
    pintarConciliacion(res.data);
    if(typeof renderPagos==='function')renderPagos();
  }).catch(()=>{out.innerHTML='<div style="color:var(--danger);">'+_t('ajs.error_red')+'</div>';});
}
function pintarConciliacion(d){
  const out=document.getElementById('concResultados');
  const fila=m=>'<td>'+escHtml(m.fecha)+'</td><td>'+cfdiMoney(m.monto)+'</td><td style="font-family:monospace;font-size:11px;">'+escHtml(m.referencia||'')+'</td><td style="font-size:11px;">'+escHtml(m.concepto||'')+'</td>';
  let h='<div style="display:flex;gap:12px;margin:8px 0 12px;font-size:12px;flex-wrap:wrap;">'+
    '<span class="badge badge-success">'+_t('ajs.conciliados')+' '+d.conciliados.length+'</span>'+
    '<span class="badge badge-warning">'+_t('ajs.dudosos')+' '+d.dudosos.length+'</span>'+
    '<span class="badge badge-gray">'+_t('ajs.sin_coincidencia')+' '+d.sin_coincidencia.length+'</span>'+
    (d.duplicados?'<span class="badge badge-info">'+_t('ajs.ya_cargados')+' '+d.duplicados+'</span>':'')+
    (d.filas_con_error&&d.filas_con_error.length?'<span class="badge badge-danger">'+_t('ajs.filas_ilegibles')+' '+d.filas_con_error.length+'</span>':'')+'</div>';
  if(d.conciliados.length)h+='<h4 style="font-size:12px;margin:8px 0;">'+_t('ajs.conciliados')+'</h4><table><thead><tr><th>'+_t('common.date')+'</th><th>'+_t('billing.amount')+'</th><th>'+_t('billing.reference')+'</th><th>'+_t('saas.col_concepto')+'</th><th>'+_t('ajs.pago')+'</th><th>'+_t('ajs.criterio')+'</th></tr></thead><tbody>'+d.conciliados.map(m=>'<tr>'+fila(m)+'<td>#'+parseInt(m.pago.trp_id,10)+' '+escHtml(m.pago.metodo||'')+'</td><td>'+escHtml(m.criterio==='REFERENCIA'?'referencia':_t('ajs.monto_fecha'))+'</td></tr>').join('')+'</tbody></table>';
  if(d.dudosos.length)h+='<h4 style="font-size:12px;margin:12px 0 8px;">'+_t('ajs.dudosos_elige_pago_correcto')+'</h4><table><thead><tr><th>'+_t('common.date')+'</th><th>'+_t('billing.amount')+'</th><th>'+_t('billing.reference')+'</th><th>'+_t('saas.col_concepto')+'</th><th>'+_t('ajs.candidatos')+'</th></tr></thead><tbody>'+d.dudosos.map(m=>'<tr>'+fila(m)+'<td>'+m.candidatos.map(c=>'<button class="btn btn-ghost btn-sm" style="margin:2px;" onclick="conciliarManual('+parseInt(m.mov_id,10)+','+parseInt(c.trp_id,10)+',this)">#'+parseInt(c.trp_id,10)+' '+escHtml((c.metodo||'')+' '+cfdiMoney(c.monto)+' '+(c.fecha||'').substring(0,10))+'</button>').join('')+'</td></tr>').join('')+'</tbody></table>';
  if(d.sin_coincidencia.length)h+='<h4 style="font-size:12px;margin:12px 0 8px;">'+_t('ajs.sin_coincidencia')+'</h4><table><thead><tr><th>'+_t('common.date')+'</th><th>'+_t('billing.amount')+'</th><th>'+_t('billing.reference')+'</th><th>'+_t('saas.col_concepto')+'</th><th>'+_t('ajs.conciliar_pago')+'</th></tr></thead><tbody>'+d.sin_coincidencia.map(m=>'<tr>'+fila(m)+'<td><input class="input" type="number" style="width:90px;display:inline-block;" id="concManual'+parseInt(m.mov_id,10)+'"> <button class="btn btn-ghost btn-sm" onclick="conciliarManual('+parseInt(m.mov_id,10)+',parseInt(document.getElementById(\'concManual'+parseInt(m.mov_id,10)+'\').value,10),this)">OK</button></td></tr>').join('')+'</tbody></table>';
  out.innerHTML=h;
}
function conciliarManual(movId,trpId,btn){
  if(!trpId){showToast(_t('ajs.indica_id_pago'),'error');return;}
  apiPost('/api/pagos/conciliacion/'+movId+'/conciliar',{trp_id:trpId}).then(res=>{
    if(res.success){showToast(_t('ajs.movimiento_conciliado_pago')+trpId,'success');const tr=btn&&btn.closest('tr');if(tr)tr.style.opacity='0.4';if(typeof renderPagos==='function')renderPagos();}
    else showToast(escHtml(_srv(res.error,'ajs.no_se_pudo_conciliar')),'error');
  });
}
async function guardarNotificaciones(){
  const notif_canales={}, notif_eventos={};
  document.querySelectorAll('[data-notif]').forEach(el=>{
    const [tipo,k]=el.getAttribute('data-notif').split(':');
    (tipo==='canal'?notif_canales:notif_eventos)[k]=el.classList.contains('active');
  });
  const r=await apiPost('/api/tenant/config',{notif_canales,notif_eventos});
  if(r&&r.success){TENANT_CFG.notif_canales=notif_canales;TENANT_CFG.notif_eventos=notif_eventos;showToast(_t('ajs.preferencias_notificacion_guardadas'),'success');}
  else showToast(_srv(r&&r.error, 'ajs.error_guardar'),'error');
}

/* ==========================================
   POLITICA DE CANCELACION
   ========================================== */
function politicaActual(){
  const p=TENANT_CFG.cancel_policy||{};
  return {
    ventana_horas: p.ventana_horas!=null?Number(p.ventana_horas):2,
    penalizacion_pct: p.penalizacion_pct!=null?Number(p.penalizacion_pct):15,
    motivos: (p.motivos&&p.motivos.length)?p.motivos:[_t('ajs.cliente_no_disponible'),_t('ajs.direccion_incorrecta'),_t('ajs.chofer_ruta'),_t('ajs.solicitud_cliente'),_t('ajs.clima_adverso'),_t('ajs.direccion_no_encontrada'),_t('ayuda.asunto_op5')]
  };
}
function loadPoliticaCancelacion(){
  const p=politicaActual();
  const v=document.getElementById('pol-ventana');if(v)v.value=p.ventana_horas;
  const c=document.getElementById('pol-pct');if(c)c.value=p.penalizacion_pct;
  const m=document.getElementById('pol-motivos');if(m)m.value=p.motivos.join('\n');
}
async function guardarPoliticaCancelacion(){
  const cancel_policy={
    ventana_horas: Math.max(0,parseFloat(document.getElementById('pol-ventana').value)||0),
    penalizacion_pct: Math.min(100,Math.max(0,parseFloat(document.getElementById('pol-pct').value)||0)),
    motivos: document.getElementById('pol-motivos').value.split('\n').map(x=>x.trim()).filter(Boolean)
  };
  const r=await apiPost('/api/tenant/config',{cancel_policy});
  if(r&&r.success){TENANT_CFG.cancel_policy=cancel_policy;showToast(_t('ajs.politica_actualizada'),'success');initCharts();}
  else showToast(_srv(r&&r.error, 'ajs.error_guardar'),'error');
}
let pedidoACancelar=null;
function abrirCancelarPedido(id){
  const p=DB_PEDIDOS.find(x=>Number(x.PED_ID)===Number(id));
  if(!p){showToast(_t('operacion.not_found'),'error');return;}
  pedidoACancelar=p;
  const pol=politicaActual();
  const fp=parseFecha(p.PED_FECHA_PEDIDO);
  const dentro=fp&&((Date.now()-fp.getTime())<=pol.ventana_horas*3600000);
  const monto=dentro?(Number(p.PED_COSTO_TOTAL||0)*pol.penalizacion_pct/100):0;
  document.getElementById('penaltyWindowText').textContent=dentro?_t('ajs.este_pedido_esta_dentro_ventana')+pol.ventana_horas+' h).':_t('ajs.este_pedido_esta_fuera_ventana');
  document.getElementById('penaltyPct').textContent=(dentro?pol.penalizacion_pct:0)+'%';
  document.getElementById('penaltyAmount').textContent=window.i18n.formatCurrency(monto);
  const sel=document.getElementById('cancel-motivo');
  sel.innerHTML='<option value="">'+_t('common.seleccionar')+'</option>'+pol.motivos.map(m=>'<option>'+escHtml(m)+'</option>').join('');
  document.getElementById('cancel-notas').value='';
  openModal('modalCancelarPedido');
}
async function confirmarCancelacion(){
  if(!pedidoACancelar)return;
  const motivo=document.getElementById('cancel-motivo').value;
  if(!motivo){showToast(_t('ajs.selecciona_motivo'),'error');return;}
  const notas=document.getElementById('cancel-notas').value.trim();
  const r=await apiPut('/api/pedidos/'+Number(pedidoACancelar.PED_ID)+'/estado',{estado:'CANCELADO',razon:motivo+(notas?' - '+notas:''),usuario:localStorage.getItem('user')||'admin'});
  if(r&&r.success){showToast(_t('admin.pedido_cancelado'),'success');closeModal('modalCancelarPedido');pedidoACancelar=null;renderPedidos();loadDashboard();initCharts();}
  else showToast(_srv(r&&r.error, 'ajs.no_se_pudo_cancelar'),'error');
}

/* ==========================================
   EXPORTAR / REPORTES (descarga real)
   ========================================== */
async function exportarEntidad(entidad,formato,extra){
  const qs=new URLSearchParams(Object.assign({format:formato||'xlsx'},extra||{}));
  try{
    const resp=await fetch(API_BASE+'/api/export/'+encodeURIComponent(entidad)+'?'+qs.toString(),{headers:{'X-Emp-Id':HEADERS['X-Emp-Id']}});
    if(!resp.ok){
      let msg=_t('ajs.no_se_pudo_exportar');
      try{const j=await resp.json();msg=j.error?_srv(j.error,'ajs.no_se_pudo_exportar'):msg;}catch(e){}
      showToast(resp.status===404?_t('ajs.no_hay_datos_exportar'):msg,'error');return;
    }
    const blob=await resp.blob();
    const cd=resp.headers.get('Content-Disposition')||'';
    const m=/filename=([^;]+)/.exec(cd);
    const name=m?m[1].replace(/"/g,'').trim():(entidad+'.'+(formato==='pdf'?'pdf':formato==='csv'?'csv':'xlsx'));
    const url=URL.createObjectURL(blob);
    const a=document.createElement('a');a.href=url;a.download=name;document.body.appendChild(a);a.click();a.remove();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
    showToast(''+_t('ajs.descargado')+' '+name,'success');
  }catch(e){showToast(_t('ajs.error_conexion_exportar'),'error');}
}
function generarReporte(formato){
  const entidad=(document.getElementById('rep-entidad')||{}).value||'pedidos';
  const desde=(document.getElementById('rep-desde')||{}).value||'';
  const hasta=(document.getElementById('rep-hasta')||{}).value||'';
  if(desde&&hasta&&desde>hasta){showToast(_t('ajs.fecha_inicio_es_posterior_fecha'),'error');return;}
  const extra={};if(desde)extra.desde=desde;if(hasta)extra.hasta=hasta;
  exportarEntidad(entidad,formato,extra);
}
document.addEventListener('DOMContentLoaded',()=>{
  const hoy=new Date(), hace=new Date(Date.now()-6*86400000);
  const iso=d=>new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,10);
  const a=document.getElementById('rep-desde'),b=document.getElementById('rep-hasta');
  if(a&&!a.value)a.value=iso(hace);if(b&&!b.value)b.value=iso(hoy);
});

/* ==========================================
   NUEVO PEDIDO (POST /api/pedidos)
   ========================================== */
function abrirNuevoPedido(){
  const cli=document.getElementById('np-cliente');
  cli.innerHTML='<option value="">'+_t('admin.sin_cliente_registrado')+'</option>'+DB_CLIENTES.filter(c=>(c.CLI_ESTATUS||'ACTIVO')!=='INACTIVO').map(c=>'<option value="'+Number(c.CLI_ID)+'">'+escHtml(c.CLI_RAZON_SOCIAL||c.CLI_NOMBRE||(''+_t('common.client')+' '+c.CLI_ID))+'</option>').join('');
  const ch=document.getElementById('np-chofer');
  ch.innerHTML='<option value="">'+_t('tenant.sin_asignar')+'</option>'+DB_CHOFERES.filter(c=>(c.CHO_ESTATUS||'ACTIVO')==='ACTIVO').map(c=>'<option value="'+Number(c.CHO_ID)+'">'+escHtml(((c.CHO_NOMBRE||'')+' '+(c.CHO_APELLIDO||'')).trim())+'</option>').join('');
  ['np-destinatario','np-telefono','np-email','np-origen','np-destino','np-colonia','np-ciudad','np-cp','np-estado-txt','np-fecha','np-notas'].forEach(id=>{const e=document.getElementById(id);if(e)e.value='';});
  // El estado va con la clave del SAT: sin el no se puede timbrar una Carta Porte.
  cargarCatalogosCP().then(cat=>{if(cat)llenarSelectCP('np-estado',cat.estados,_t('ajs.sin_especificar'));});
  document.getElementById('np-bultos').value=1;document.getElementById('np-peso').value=1;document.getElementById('np-monto').value=0;
  document.getElementById('np-prioridad').value='NORMAL';document.getElementById('np-pago').value='EFECTIVO';
  // Cotizacion con las tarifas de la zona (lo que hacia "Nuevo envio" del panel-tenant).
  ['np-dim','np-descripcion','np-referencia'].forEach(id=>{const e=document.getElementById(id);if(e)e.value='';});
  document.getElementById('np-valor').value=0;document.getElementById('np-servicio').value='ESTANDAR';
  const zs=document.getElementById('np-zona');
  const pintarZonas=()=>{zs.innerHTML='<option value="">'+_t('admin.np_sin_zona')+'</option>'+(DB_ZONAS||[]).map(z=>'<option value="'+Number(z.ZON_ID)+'">'+escHtml(z.ZON_NOMBRE)+'</option>').join('');};
  pintarZonas();
  if(!(DB_ZONAS||[]).length)apiGet('/api/zonas').then(res=>{if(res&&res.success){DB_ZONAS=res.data||[];pintarZonas();}});
  const cot=document.getElementById('np-cotizacion');cot.style.display='none';cot.textContent='';
  openModal('modalNuevoPedido');
}
let npCotizacionSeq=0;
function npCotizar(){
  const v=id=>(document.getElementById(id).value||'').trim();
  const cot=document.getElementById('np-cotizacion');
  const zona=v('np-zona');
  if(!zona){cot.style.display='none';return;}
  const cuerpo={zona_id:Number(zona),servicio:v('np-servicio')||'ESTANDAR',prioridad:v('np-prioridad')||'NORMAL',
    peso_kg:parseFloat(v('np-peso'))||1,valor_declarado:parseFloat(v('np-valor'))||0};
  const m=v('np-dim').toLowerCase().match(/(\d+(?:[.,]\d+)?)\s*[x*]\s*(\d+(?:[.,]\d+)?)\s*[x*]\s*(\d+(?:[.,]\d+)?)/);
  if(m){const n=x=>parseFloat(x.replace(',','.'))||0;cuerpo.largo_cm=n(m[1]);cuerpo.ancho_cm=n(m[2]);cuerpo.alto_cm=n(m[3]);}
  const seq=++npCotizacionSeq;
  apiPost('/api/zonas/cotizar',cuerpo).then(res=>{
    if(seq!==npCotizacionSeq)return;
    cot.style.display='';
    if(!res||!res.success){cot.style.color='var(--warning)';cot.textContent=_srv(res&&res.error,'admin.np_sin_tarifa');return;}
    const d=res.data;
    document.getElementById('np-monto').value=d.total;
    cot.style.color='var(--text-secondary)';
    cot.textContent=_t('tenant.costo_estimado')+' '+formatCurrency(d.total)+
      (d.recargo_urgente?' · '+_t('admin.np_incluye_urgente',{monto:formatCurrency(d.recargo_urgente)}):'');
  });
}
function npClienteCambio(){
  const id=document.getElementById('np-cliente').value;
  const c=DB_CLIENTES.find(x=>String(x.CLI_ID)===id);
  if(!c)return;
  const set=(i,v)=>{const e=document.getElementById(i);if(e&&!e.value&&v)e.value=v;};
  set('np-destinatario',c.CLI_CONTACTO||c.CLI_RAZON_SOCIAL);set('np-telefono',c.CLI_TELEFONO);set('np-email',c.CLI_EMAIL);
  set('np-origen',c.CLI_DIRECCION);set('np-ciudad',c.CLI_CIUDAD);
}
async function crearPedidoAdmin(){
  const v=id=>(document.getElementById(id).value||'').trim();
  const destinatario=v('np-destinatario'), destino=v('np-destino');
  if(!destinatario||!destino){showToast(_t('ajs.destinatario_destino_son_obligatorios'),'error');return;}
  const btn=document.getElementById('np-guardar');btn.disabled=true;
  const body={
    cliId:v('np-cliente')?Number(v('np-cliente')):null, clienteNombre:destinatario, clienteTelefono:v('np-telefono'),
    clienteEmail:v('np-email'), origenDir:v('np-origen'), destinoDir:destino, destinoCol:v('np-colonia'),
    destinoCiudad:v('np-ciudad'), destinoCp:v('np-cp'),
    // Fuera de Mexico el estado/provincia es texto libre (el catalogo del SAT solo aplica en Mexico).
    destinoEstado:window.i18n.esMexico()?v('np-estado'):v('np-estado-txt'),
    prioridad:v('np-prioridad')||'NORMAL',
    fechaEntregaEst:v('np-fecha')?v('np-fecha')+' 23:59:00':'', bultos:Math.max(1,parseInt(v('np-bultos'))||1),
    pesoKg:parseFloat(v('np-peso'))||0, costoTotal:parseFloat(v('np-monto'))||0, formaPago:v('np-pago')||'EFECTIVO',
    instrucciones:v('np-notas'), tipoEnvio:v('np-servicio')||'ESTANDAR', referencia:v('np-referencia'),
    descripcion:v('np-descripcion'), valorDeclarado:parseFloat(v('np-valor'))||0,
    sucId:v('np-sucursal')?Number(v('np-sucursal')):null
  };
  try{
    const r=await apiPost('/api/pedidos',body);
    if(!r||!r.success){if(!avisoLimitePlan(r))showToast(_srv(r&&r.error, 'ajs.no_se_pudo_crear_pedido'),'error');return;}
    const cho=v('np-chofer');
    if(cho&&r.ped_id){
      const a=await apiPost('/api/pedidos/'+Number(r.ped_id)+'/asignar',{cho_id:Number(cho),usuario:localStorage.getItem('user')||'admin'});
      if(!a||!a.success)showToast(_t('ajs.pedido_creado_pero_no_se')+' '+_srv(a&&a.error,'common.error'),'error');
    }
    showToast(_t('ajs.pedido_creado'),'success');closeModal('modalNuevoPedido');renderPedidos();loadDashboard();initCharts();
  }finally{btn.disabled=false;}
}

/* ==========================================
   CUENTA DE ACCESO DEL CHOFER (PUT /api/choferes/<id>/link-usuario)
   ========================================== */
let choferAVincular=null;
async function abrirLinkUsuario(choId){
  const c=DB_CHOFERES.find(x=>Number(x.CHO_ID)===Number(choId));if(!c)return;
  choferAVincular=c;
  if(!DB_USUARIOS.length){const r=await apiGet('/api/usuarios');DB_USUARIOS=r.data||[];}
  const usados=new Set(DB_CHOFERES.filter(x=>x.CHO_USU_ID&&Number(x.CHO_ID)!==Number(choId)).map(x=>String(x.CHO_USU_ID)));
  const opciones=DB_USUARIOS.filter(u=>(u.USU_ROL||'')==='chofer'&&!usados.has(String(u.USU_ID)));
  document.getElementById('link-chofer-nombre').textContent=((c.CHO_NOMBRE||'')+' '+(c.CHO_APELLIDO||'')).trim();
  const sel=document.getElementById('link-usuario-select');
  sel.innerHTML=opciones.length?opciones.map(u=>'<option value="'+Number(u.USU_ID)+'">'+escHtml((u.USU_NOMBRE||'')+' ('+(u.USU_USUARIO||'')+')')+'</option>').join(''):'<option value="">'+_t('ajs.no_hay_usuarios_rol_chofer')+'</option>';
  if(c.CHO_USU_ID)sel.value=String(c.CHO_USU_ID);
  openModal('modalLinkUsuario');
}
async function guardarLinkUsuario(){
  const usu=document.getElementById('link-usuario-select').value;
  if(!usu||!choferAVincular){showToast(_t('ajs.selecciona_usuario_rol_chofer'),'error');return;}
  const r=await apiPut('/api/choferes/'+Number(choferAVincular.CHO_ID)+'/link-usuario',{usu_id:Number(usu)});
  if(r&&r.success){showToast(_t('ajs.chofer_vinculado_cuenta_acceso'),'success');closeModal('modalLinkUsuario');renderChoferes();}
  else showToast(_srv(r&&r.error, 'ajs.no_se_pudo_vincular'),'error');
}

/* ==========================================
   LINK DE SEGUIMIENTO PARA EL CLIENTE FINAL (POST /api/cliente-final)
   ========================================== */
async function generarTrackingLink(pedId){
  const r=await apiPost('/api/cliente-final',{pedId:Number(pedId)});
  if(!r||!r.success||!r.url){showToast(_srv(r&&r.error, 'ajs.no_se_pudo_generar_link'),'error');return;}
  document.getElementById('tl-pedido').textContent=r.pedido||('#'+pedId);
  document.getElementById('tl-url').value=r.url;
  document.getElementById('tl-abrir').href=r.url;
  const p=DB_PEDIDOS.find(x=>Number(x.PED_ID)===Number(pedId));
  const tel=p&&p.PED_CLIENTE_TELEFONO?String(p.PED_CLIENTE_TELEFONO).replace(/\D/g,''):'';
  const texto=_t('ajs.sigue_pedido_aqui',{pedido:r.pedido||'',url:r.url});
  document.getElementById('tl-whatsapp').href='https://wa.me/'+(tel?(tel.length===10&&window.i18n.esMexico()?'52'+tel:tel):'')+'?text='+encodeURIComponent(texto);
  openModal('modalTrackingLink');
}
function copiarTrackingLink(){
  const v=document.getElementById('tl-url').value;
  (navigator.clipboard?navigator.clipboard.writeText(v):Promise.reject()).then(()=>showToast(_t('ajs.link_copiado'),'success')).catch(()=>{document.getElementById('tl-url').select();document.execCommand('copy');showToast(_t('ajs.link_copiado'),'success');});
}

/* ==========================================
   MARCA (WHITE LABEL)
   ========================================== */
let CNAME_TARGET='';
async function loadMarca(){
  const r=await apiGet('/api/whitelabel/'+encodeURIComponent(HEADERS['X-Emp-Id']));
  if(!r||!r.success||!r.data)return;
  const b=r.data.branding||{};
  CNAME_TARGET=r.data.cname_target||'';
  const set=(id,v)=>{const e=document.getElementById(id);if(e&&v!=null)e.value=v;};
  set('wl-nombre',b.nombre||r.data.EMP_NOMBRE||'');set('wl-logo',b.logo_url||'');
  set('wl-color-primary',b.color_primary||'#4F46E5');set('wl-color-secondary',b.color_secondary||'#7C3AED');set('wl-color-bg',b.color_bg||'#F9FAFB');
  set('wl-footer',b.footer_text||'');set('wl-dominio',b.dominio||'');
  const t=document.getElementById('wl-tel-chofer');if(t)t.classList.toggle('active',!!r.data.tracking_mostrar_telefono_chofer);
  previewMarca();actualizarCname();
  if(window.LMBrand&&r.data.branding)LMBrand.apply(r.data.branding);
}
function previewMarca(){
  const g=id=>(document.getElementById(id)||{}).value||'';
  const head=document.getElementById('wl-prev-head');if(!head)return;
  head.style.background=safeColor(g('wl-color-primary'),'#4F46E5');
  document.getElementById('wl-prev-body').style.background=safeColor(g('wl-color-bg'),'#F9FAFB');
  document.getElementById('wl-prev-btn').style.background=safeColor(g('wl-color-secondary'),'#7C3AED');
  document.getElementById('wl-prev-nombre').textContent=g('wl-nombre')||_t('onboarding.tu_empresa');
  const logo=g('wl-logo'), img=document.getElementById('wl-prev-logo');
  if(/^https:\/\//.test(logo)||/^data:image\//.test(logo)){img.src=logo;img.style.display='';}else{img.removeAttribute('src');img.style.display='none';}
}
function cargarLogoArchivo(input){
  const f=input.files&&input.files[0];if(!f)return;
  if(f.size>200*1024){showToast(_t('ajs.logo_debe_pesar_maximo_200'),'error');input.value='';return;}
  const rd=new FileReader();
  rd.onload=()=>{document.getElementById('wl-logo').value=rd.result;previewMarca();};
  rd.readAsDataURL(f);
}
function actualizarCname(){
  const box=document.getElementById('wl-cname');if(!box)return;
  const dom=((document.getElementById('wl-dominio')||{}).value||'').trim().toLowerCase().replace(/^https?:\/\//,'').split('/')[0];
  if(!dom){box.textContent=_t('ajs.opcional_usa_propio_dominio_p');return;}
  box.innerHTML='<strong>'+_t('ajs.pasos_activar')+' '+escHtml(dom)+':</strong><br>'+
    ''+_t('ajs.1_dns_dominio_crea_registro')+' <code>CNAME</code>: <code>'+escHtml(dom)+'</code> &rarr; <code>'+escHtml(CNAME_TARGET||window.location.hostname)+'</code>.<br>'+
    ''+_t('ajs.2_guarda_marca_aqui_abre')+'<br>'+
    ''+_t('ajs.3_cuando_dns_propague_minutos')+' '+escHtml(dom)+'.';
}
async function guardarMarca(){
  const g=id=>((document.getElementById(id)||{}).value||'').trim();
  const body={nombre:g('wl-nombre'),logo_url:g('wl-logo'),color_primary:g('wl-color-primary'),color_secondary:g('wl-color-secondary'),
    color_bg:g('wl-color-bg'),footer_text:g('wl-footer'),dominio:g('wl-dominio')};
  const r=await apiPost('/api/whitelabel/config',body);
  if(!r||!r.success){showToast(_srv(r&&r.error, 'ajs.no_se_pudo_guardar_marca'),'error');return;}
  const tel=document.getElementById('wl-tel-chofer');
  await apiPost('/api/tenant/config',{tracking_mostrar_telefono_chofer:!!(tel&&tel.classList.contains('active'))});
  showToast(_t('ajs.marca_guardada'),'success');
  loadMarca();
}
document.addEventListener('DOMContentLoaded',()=>{setTimeout(loadMarca,300);});

// ===== Cerrar la cuenta de la empresa =====
// Se pide el nombre tal cual y la contrasena: dos cosas que solo sabe quien
// manda, para que nadie cierre la cuenta por un clic de mas.
async function abrirBajaEmpresa() {
  const n = document.getElementById('bajaNombre'); if (n) n.value = '';
  const p = document.getElementById('bajaPassword'); if (p) p.value = '';
  pintarBajaMsg('', '');
  openModal('modalBajaEmpresa');
  // Hay que escribir el nombre TAL CUAL, asi que se muestra cual es: pedir
  // algo exacto sin decir que es, solo frustra.
  const hint = document.getElementById('bajaNombreHint');
  if (hint) {
    hint.textContent = '';
    try {
      const r = await apiGet('/api/whitelabel/' + encodeURIComponent(HEADERS['X-Emp-Id']));
      const nombre = (r && r.data && (r.data.EMP_NOMBRE || (r.data.branding || {}).nombre)) || '';
      if (nombre) hint.textContent = ''+_t('ajs.tal_cual')+' ' + nombre;
    } catch (e) { /* sin el dato igual se puede escribir el nombre */ }
  }
}

function pintarBajaMsg(texto, tipo) {
  const el = document.getElementById('bajaMsg');
  if (!el) return;
  el.textContent = texto || '';
  el.style.display = texto ? 'block' : 'none';
  el.style.background = tipo === 'ok' ? 'rgba(16,185,129,0.12)' : 'rgba(239,68,68,0.12)';
  el.style.color = tipo === 'ok' ? 'var(--success)' : 'var(--danger)';
}

async function confirmarBajaEmpresa() {
  const btn = document.getElementById('bajaConfirmar');
  const confirmacion = (document.getElementById('bajaNombre') || {}).value || '';
  const password = (document.getElementById('bajaPassword') || {}).value || '';
  if (!confirmacion.trim() || !password) {
    pintarBajaMsg(_t('ajs.escribe_nombre_empresa_contrasena'), 'err');
    return;
  }
  btn.disabled = true;
  try {
    const r = await apiPost('/api/empresa/baja', { confirmacion: confirmacion, password: password });
    if (r && r.success) {
      // Ya no hay sesion que valga: se avisa y se sale.
      pintarBajaMsg(_srv(r.message, 'srv.baja_ok') + ' ' + _srv(r.conservado || ''), 'ok');
      setTimeout(function () { window.location.href = '/login'; }, 4000);
    } else {
      pintarBajaMsg(_srv(r && r.error, 'ajs.no_se_pudo_cerrar_cuenta'), 'err');
      btn.disabled = false;
    }
  } catch (e) {
    pintarBajaMsg(_t('ajs.no_hay_conexion_intenta_nuevo'), 'err');
    btn.disabled = false;
  }
}

/* ==========================================
   HISTORIAL DE RUTAS Y REPRODUCCION (GET /api/tracking/<cho>/recorrido)
   ========================================== */
let recMapa=null, recLinea=null, recMarca=null, recPuntos=[], recTimer=null, recChofer=null;
function hoyNegocio(){
  try{return new Intl.DateTimeFormat('en-CA',{timeZone:zonaNegocio(),year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());}
  catch(e){return new Date().toISOString().slice(0,10);}
}
/* Zona horaria de la empresa (Pais y moneda); Mexico si aun no se conoce. */
function zonaNegocio(){
  const z=(window.i18n&&window.i18n.region&&window.i18n.region.zona_horaria)||'';
  try{if(z){new Intl.DateTimeFormat('en',{timeZone:z});return z;}}catch(e){}
  return 'America/Mexico_City';
}
function abrirRecorrido(choId,nombre){
  recChofer=choId;
  document.getElementById('rec-chofer').textContent=nombre||'';
  document.getElementById('rec-fecha').value=hoyNegocio();
  openModal('modalRecorrido');
  setTimeout(()=>{
    if(!recMapa){
      recMapa=L.map('rec-mapa').setView([19.4326,-99.1332],12);
      L.tileLayer(getTheme()==='dark'?'https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png':'https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png',{attribution:''}).addTo(recMapa);
    }
    recMapa.invalidateSize();
    cargarRecorrido();
  },200);
}
function cerrarRecorrido(){pararRecorrido();closeModal('modalRecorrido');}
function pararRecorrido(){if(recTimer){clearInterval(recTimer);recTimer=null;}}
function cargarRecorrido(){
  pararRecorrido();
  const fecha=document.getElementById('rec-fecha').value||hoyNegocio();
  apiGet('/api/tracking/'+Number(recChofer)+'/recorrido?fecha='+encodeURIComponent(fecha)).then(res=>{
    const d=(res&&res.success&&res.data)||{puntos:[],km:0};
    recPuntos=d.puntos||[];
    if(recLinea){recMapa.removeLayer(recLinea);recLinea=null;}
    if(recMarca){recMapa.removeLayer(recMarca);recMarca=null;}
    const slider=document.getElementById('rec-slider');
    slider.max=Math.max(0,recPuntos.length-1);slider.value=0;
    document.getElementById('rec-resumen').textContent=recPuntos.length
      ?_t('admin.recorrido_resumen',{puntos:window.i18n.formatNumber(recPuntos.length),km:window.i18n.formatNumber(d.km||0)})
      :_t('admin.recorrido_sin_datos');
    document.getElementById('rec-hora').textContent='';
    if(!recPuntos.length||!recMapa)return;
    const ll=recPuntos.map(p=>[p.lat,p.lng]);
    recLinea=L.polyline(ll,{color:'#6366f1',weight:4,opacity:.8}).addTo(recMapa);
    recMarca=L.circleMarker(ll[0],{radius:7,color:'#fff',weight:2,fillColor:'#10b981',fillOpacity:1}).addTo(recMapa);
    try{recMapa.fitBounds(recLinea.getBounds().pad(0.15));}catch(e){}
    moverRecorrido(0);
  });
}
function moverRecorrido(i){
  i=Number(i)||0;
  const p=recPuntos[i];if(!p)return;
  if(recMarca)recMarca.setLatLng([p.lat,p.lng]);
  document.getElementById('rec-slider').value=i;
  // TRK_FECHA llega en UTC: se muestra en la hora del negocio y el idioma activo.
  let hora=p.fecha||'';
  try{const d=new Date(String(p.fecha).replace(' ','T')+'Z');if(!isNaN(d))hora=d.toLocaleString(window.i18n._getLocale?window.i18n._getLocale():window.i18n.getLanguage(),{timeZone:zonaNegocio(),hour:'2-digit',minute:'2-digit',second:'2-digit',day:'2-digit',month:'short'});}catch(e){}
  document.getElementById('rec-hora').textContent=_t('admin.recorrido_hora',{hora:hora})+
    (p.velocidad?' · '+window.i18n.formatSpeed(p.velocidad):'');
}
function reproducirRecorrido(){
  if(recTimer){pararRecorrido();return;}
  if(!recPuntos.length)return;
  let i=Number(document.getElementById('rec-slider').value)||0;
  if(i>=recPuntos.length-1)i=0;
  const paso=Math.max(1,Math.round(recPuntos.length/300));
  recTimer=setInterval(()=>{
    i=Math.min(recPuntos.length-1,i+paso);moverRecorrido(i);
    if(i>=recPuntos.length-1)pararRecorrido();
  },60);
}

/* Estado del servicio en tiempo real (sla.html lo promete en la plataforma). */
function cargarEstadoServicio(){
  fetch(API_BASE+'/api/health').then(r=>r.json().then(j=>({ok:r.ok,j}))).then(({ok,j})=>{
    const bien=ok&&j&&j.status==='OK'&&(!j.database||j.database.status==='OK');
    document.getElementById('estado-servicio-punto').style.background=bien?'var(--success)':'var(--danger)';
    document.getElementById('estado-servicio-texto').textContent=bien?_t('admin.estado_servicio_ok'):_t('admin.estado_servicio_falla');
    document.getElementById('estado-servicio-hora').textContent='· '+new Date().toLocaleTimeString(window.i18n.getLanguage());
  }).catch(()=>{
    document.getElementById('estado-servicio-punto').style.background='var(--danger)';
    document.getElementById('estado-servicio-texto').textContent=_t('admin.estado_servicio_falla');
  });
}

/* ==========================================
   MULTI-SUCURSAL (plan Enterprise)
   ========================================== */
let DB_SUCURSALES=[];
function cargarSucursales(){
  apiGet('/api/sucursales').then(res=>{
    if(!res||!res.success)return;
    DB_SUCURSALES=res.data||[];
    const opciones=DB_SUCURSALES.map(x=>'<option value="'+Number(x.SUC_ID)+'">'+escHtml(x.SUC_NOMBRE)+'</option>').join('');
    const hay=DB_SUCURSALES.length>0;
    [['pedSucursalFilter','admin.sucursal_todas'],['np-sucursal','admin.sucursal_ninguna'],['cho-sucursal','admin.sucursal_ninguna']].forEach(([id,k])=>{
      const el=document.getElementById(id);if(!el)return;
      const val=el.value;el.innerHTML='<option value="">'+_t(k)+'</option>'+opciones;el.value=val;
    });
    const f=document.getElementById('pedSucursalFilter');if(f)f.style.display=hay?'':'none';
    ['np-sucursal-box','cho-sucursal-box'].forEach(id=>{const b=document.getElementById(id);if(b)b.style.display=hay?'':'none';});
    const lista=document.getElementById('suc-lista');
    if(lista)lista.innerHTML=hay?DB_SUCURSALES.map(x=>'<div style="display:flex;justify-content:space-between;align-items:center;padding:8px 0;border-bottom:1px solid var(--border-primary);font-size:12px;">'+
      '<div><b>'+escHtml(x.SUC_NOMBRE)+'</b> <span style="color:var(--text-muted);">'+escHtml(x.SUC_DIRECCION||'')+'</span>'+
      '<div style="font-size:11px;color:var(--text-muted);">'+_t('admin.sucursal_conteo',{choferes:window.i18n.formatNumber(x.CHOFERES||0),pedidos:window.i18n.formatNumber(x.PEDIDOS||0)})+'</div></div>'+
      '<button class="btn btn-ghost btn-sm" style="color:var(--danger,#ef4444);" onclick="bajaSucursal('+Number(x.SUC_ID)+','+jsArg(x.SUC_NOMBRE)+')" title="'+_t('common.delete')+'"><i class="fas fa-trash" style="font-size:10px;"></i></button></div>').join('')
      :'<div style="font-size:12px;color:var(--text-muted);">'+_t('admin.sucursal_sin')+'</div>';
    const plan=document.getElementById('suc-plan');if(plan)plan.style.display=res.permitida?'none':'';
    const btn=document.getElementById('suc-agregar');if(btn)btn.disabled=!res.permitida;
  });
}
function agregarSucursal(){
  const v=id=>(document.getElementById(id).value||'').trim();
  if(!v('suc-nombre')){showToast(_t('admin.sucursal_nombre_obligatorio'),'error');return;}
  apiPost('/api/sucursales',{nombre:v('suc-nombre'),direccion:v('suc-direccion'),telefono:v('suc-telefono')}).then(res=>{
    if(res&&res.success){['suc-nombre','suc-direccion','suc-telefono'].forEach(id=>{document.getElementById(id).value='';});showToast(_t('admin.sucursal_creada'),'success');cargarSucursales();}
    else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}
function bajaSucursal(id,nombre){
  if(!confirm(_t('admin.sucursal_confirmar_baja',{nombre:nombre})))return;
  apiDelete('/api/sucursales/'+id).then(res=>{
    if(res&&res.success){showToast(_t('admin.sucursal_baja'),'success');cargarSucursales();renderPedidos();}
    else showToast(_srv(res&&res.error,'ajs.error_eliminar'),'error');
  });
}

/* ==========================================
   MANTENIMIENTO PREVENTIVO (odometro, servicios y ordenes reales)
   ========================================== */
function cargarMantenimiento(){
  const tb=document.getElementById('manttoTableBody');if(!tb)return;
  const n=v=>window.i18n.formatNumber(Math.round(Number(v)||0));
  apiGet('/api/mantenimiento/unidades').then(res=>{
    if(!res||!res.success)return;
    const aj=res.ajustes||{};
    document.getElementById('mantto-ajustes').textContent=_t('admin.mantto_ajustes',{intervalo:n(aj.intervalo_km),alerta:n(aj.alerta_km)});
    const est={AL_CORRIENTE:['admin.mantto_al_corriente','var(--success)'],PROXIMO:['admin.mantto_proximo_estado','var(--warning)'],VENCIDO:['admin.mantto_vencido','var(--danger)']};
    const filas=res.data||[];
    tb.innerHTML=filas.length?filas.map(u=>{const e=est[u.estado]||est.AL_CORRIENTE;return '<tr><td>'+escHtml(u.VEH_UNIDAD||u.VEH_PLACAS||('#'+u.VEH_ID))+'</td><td>'+n(u.km)+'</td><td>'+n(u.proximo_servicio_km)+'</td><td>'+n(u.faltan_km)+'</td>'+
      '<td><span style="color:'+e[1]+';font-weight:600;">'+_t(e[0])+'</span></td><td><div style="display:flex;gap:4px;">'+
      '<button class="btn btn-ghost btn-sm" onclick="actualizarKmVehiculo('+Number(u.VEH_ID)+','+Number(u.km||0)+')" title="'+_t('admin.mantto_actualizar_km')+'"><i class="fas fa-tachometer-alt" style="font-size:10px;"></i></button>'+
      '<button class="btn btn-ghost btn-sm" onclick="registrarServicioVehiculo('+Number(u.VEH_ID)+','+Number(u.km||0)+')" title="'+_t('admin.mantto_registrar')+'"><i class="fas fa-wrench" style="font-size:10px;"></i></button></div></td></tr>';}).join('')
      :'<tr><td colspan="6" style="text-align:center;color:var(--text-muted);padding:14px;">'+_t('admin.mantto_sin_unidades')+'</td></tr>';
  });
  apiGet('/api/mantenimiento/ots').then(res=>{
    const ob=document.getElementById('manttoOtsBody');if(!ob)return;
    const filas=((res&&res.data)||[]).slice(0,10);
    ob.innerHTML=filas.length?filas.map(o=>'<tr><td>'+escHtml(o.OT_FECHA||'')+'</td><td>'+escHtml(o.VEH_UNIDAD||o.VEH_PLACAS||'')+'</td><td>'+_t(o.OT_TIPO==='REVISION'?'admin.mantto_revision':'admin.mantto_servicio')+'</td><td>'+n(o.OT_KM)+'</td><td>'+statusBadge(String(o.OT_ESTADO||'').toLowerCase())+'</td></tr>').join('')
      :'<tr><td colspan="5" style="text-align:center;color:var(--text-muted);padding:14px;">'+_t('admin.mantto_sin_ordenes')+'</td></tr>';
  });
}
function actualizarKmVehiculo(id,actual){
  const v=prompt(_t('admin.mantto_prompt_km'),String(actual||0));if(v===null)return;
  apiPost('/api/mantenimiento/unidades/'+id+'/km',{km:parseFloat(String(v).replace(',','.'))}).then(res=>{
    if(res&&res.success){showToast(_t('admin.mantto_km_ok'),'success');cargarMantenimiento();}
    else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}
function registrarServicioVehiculo(id,actual){
  const v=prompt(_t('admin.mantto_prompt_servicio'),String(actual||0));if(v===null)return;
  apiPost('/api/mantenimiento/unidades/'+id+'/servicio',{km:parseFloat(String(v).replace(',','.'))}).then(res=>{
    if(res&&res.success){showToast(_t('admin.mantto_servicio_ok'),'success');cargarMantenimiento();}
    else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
  });
}

/* Complemento de pagos: cobro de una factura PPD con su CFDI tipo P. */
async function registrarPagoCFDI(id){
  const r=await apiGet('/api/cfdi/facturas/'+id+'/pagos');
  const saldo=(r&&r.success&&r.data)?r.data.saldo:0;
  if(!(saldo>0)){showToast(_t('admin.cfdi_ya_pagada'),'info');return;}
  const monto=prompt(_t('admin.cfdi_prompt_monto',{saldo:formatCurrency(saldo)}),String(saldo));if(monto===null)return;
  const forma=prompt(_t('admin.cfdi_prompt_forma'),'03');if(forma===null)return;
  const res=await apiPost('/api/cfdi/facturas/'+id+'/pago',{monto:parseFloat(String(monto).replace(',','.')),formaPago:String(forma).trim()});
  if(res&&res.success){showToast(_srv(res.message,'admin.cfdi_pago_ok'),'success');renderCFDI();}
  else showToast(_srv(res&&res.error,'ajs.error_guardar'),'error');
}


/* ==========================================
   FACTURAS FUERA DE MEXICO (factura generica)
   ========================================== */
let FG_CFG = null;
function fgAgregarLinea(desc, cant, precio){
  const tb=document.getElementById('fg-lineas');if(!tb)return;
  const tr=document.createElement('tr');
  tr.innerHTML='<td><input type="text" class="input fg-desc"></td><td><input type="number" class="input fg-cant" min="0" step="any" value="1" style="width:90px;"></td>'+
    '<td><input type="number" class="input fg-precio" min="0" step="any" style="width:120px;"></td>'+
    '<td><button class="btn btn-ghost btn-sm" title="'+escHtml(_t('pais.fg_quitar'))+'" onclick="this.closest(\'tr\').remove()"><i class="fas fa-times" style="font-size:10px;"></i></button></td>';
  tb.appendChild(tr);
  if(desc)tr.querySelector('.fg-desc').value=desc;
  if(cant)tr.querySelector('.fg-cant').value=cant;
  if(precio!==undefined)tr.querySelector('.fg-precio').value=precio;
}
let FG_PED=null, FG_PEDIDOS=[];
function cargarPedidosFacturables(){
  apiGet('/api/facturas-genericas/pedidos').then(res=>{
    const sel=document.getElementById('fg-pedido');if(!sel||!res||!res.success)return;
    FG_PEDIDOS=res.data||[];
    const actual=sel.value;
    sel.innerHTML='<option value="">'+escHtml(_t('pais.fg_sin_envio'))+'</option>'+FG_PEDIDOS.map(p=>
      '<option value="'+Number(p.id)+'">'+escHtml(_t('pais.fg_envio_num',{numero:p.numero})+' · '+(p.cliente||'-')+' · '+window.i18n.formatCurrency(p.total))+'</option>').join('');
    if(actual&&FG_PEDIDOS.some(p=>String(p.id)===actual))sel.value=actual;
  });
}
/* Facturar un envio entregado: el servidor pone el concepto con el costo del
   pedido y lo liga a la factura (un envio se factura una vez). */
function fgDesdePedido(){
  const sel=document.getElementById('fg-pedido');
  const p=FG_PEDIDOS.find(x=>String(x.id)===sel.value);
  document.querySelectorAll('#fg-lineas tr[data-ped]').forEach(tr=>tr.remove());
  FG_PED=p?Number(p.id):null;
  if(!p){if(!document.querySelector('#fg-lineas tr'))fgAgregarLinea();return;}
  const set=(id,v)=>{const e=document.getElementById(id);if(e&&!e.value.trim()&&v)e.value=v;};
  set('fg-rec-nombre',p.cliente);set('fg-rec-email',p.email);set('fg-rec-dir',p.direccion);
  // Quita la linea vacia del formulario y muestra la del envio (solo lectura).
  document.querySelectorAll('#fg-lineas tr').forEach(tr=>{if(!tr.querySelector('.fg-desc').value.trim())tr.remove();});
  fgAgregarLinea(_t('pais.fg_envio_num',{numero:p.numero}),1,p.total);
  const tr=document.querySelector('#fg-lineas tr:last-child');tr.setAttribute('data-ped',String(p.id));
  tr.querySelectorAll('input').forEach(i=>{i.readOnly=true;});
}
function cargarFacturasGen(){
  cargarPedidosFacturables();
  apiGet('/api/facturas-genericas').then(res=>{
    if(!res||!res.success)return;
    FG_CFG=res;
    const tasa=document.getElementById('fg-tasa');if(tasa&&tasa.value==='')tasa.value=res.tasa;
    const aviso=document.getElementById('fg-aviso');
    if(aviso){
      if(res.factura_electronica){aviso.style.display='';aviso.textContent=_t('pais.aviso_factura_local',{sistema:res.factura_electronica});}
      // EE.UU., Canada, Brasil, Alemania: la tasa o la e-Rechnung tienen reglas propias.
      else if(res.aviso_fiscal){aviso.style.display='';aviso.textContent=_t(['pais','aviso_fiscal_'+res.pais].join('.'));}
      else aviso.style.display='none';
    }
    const tb=document.getElementById('fgTableBody');if(!tb)return;
    if(!document.querySelector('#fg-lineas tr'))fgAgregarLinea();
    if(!res.data.length){tb.innerHTML='<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:24px;">'+_t('pais.fg_sin_facturas')+'</td></tr>';return;}
    tb.innerHTML=res.data.map(f=>'<tr><td>'+escHtml(f.folio)+(f.valida_fiscal?'':' <span class="badge badge-warning">'+escHtml(_t('pais.fg_interna'))+'</span>')+'</td>'+
      '<td>'+escHtml(window.i18n.formatDate(f.fecha))+'</td><td>'+escHtml(f.receptor.nombre)+'</td><td>'+escHtml(f.receptor.numero_fiscal||'-')+'</td>'+
      '<td>'+escHtml(window.i18n.formatCurrency(f.total,f.moneda))+'</td><td>'+statusBadge((f.estatus||'').toLowerCase())+'</td>'+
      '<td><button class="btn btn-ghost btn-sm" onclick="fgAbrir('+Number(f.id)+',\'html\')" title="'+escHtml(_t('pais.fg_imprimir'))+'"><i class="fas fa-print" style="font-size:10px;"></i></button> '+
      '<button class="btn btn-ghost btn-sm" onclick="fgAbrir('+Number(f.id)+',\'pdf\')">PDF</button> '+
      (f.estatus==='ANULADA'?'':'<button class="btn btn-ghost btn-sm" onclick="fgAnular('+Number(f.id)+')" title="'+escHtml(_t('pais.fg_anular'))+'"><i class="fas fa-ban" style="font-size:10px;"></i></button>')+
      '</td></tr>').join('');
  });
}
function fgAbrir(id, fmt){
  // La pestana se abre en el clic: abierta despues del fetch, el bloqueador de
  // ventanas emergentes del navegador la cerraba y "Imprimir" no hacia nada.
  let w=null;try{w=window.open('','_blank');}catch(e){w=null;}
  fetch(API_BASE+'/api/facturas-genericas/'+id+'/'+fmt+'?lang='+encodeURIComponent(window.i18n.lang),{headers:HEADERS})
    .then(r=>{if(!r.ok)throw new Error(String(r.status));return r.blob();}).then(b=>{const u=URL.createObjectURL(b);
      if(w&&!w.closed)w.location.href=u;else window.open(u,'_blank');setTimeout(()=>URL.revokeObjectURL(u),60000);})
    .catch(()=>{if(w&&!w.closed)w.close();showToast(_t('tracking.connection_error'),'error');});
}
function fgEmitir(){
  const conceptos=[...document.querySelectorAll('#fg-lineas tr:not([data-ped])')].map(tr=>({
    descripcion:tr.querySelector('.fg-desc').value.trim(),
    cantidad:parseFloat(tr.querySelector('.fg-cant').value||'0'),
    precio_unitario:parseFloat(tr.querySelector('.fg-precio').value||'0')})).filter(c=>c.descripcion);
  const body={receptor:{nombre:document.getElementById('fg-rec-nombre').value.trim(),
    numero_fiscal:document.getElementById('fg-rec-fiscal').value.trim(),
    direccion:document.getElementById('fg-rec-dir').value.trim(),
    email:document.getElementById('fg-rec-email').value.trim()},
    conceptos:conceptos,tasa:document.getElementById('fg-tasa').value,
    precios_con_impuesto:document.getElementById('fg-con-impuesto').checked,idioma:window.i18n.lang};
  if(FG_PED)body.ped_id=FG_PED;
  apiPost('/api/facturas-genericas',body).then(res=>{
    if(!res.success){showToast(_srv(res.error,'common.error'),'error');return;}
    showToast(_srv(res.message,'pais.fg_emitida'),res.data&&res.data.valida_fiscal?'success':'warning');
    document.getElementById('fg-lineas').innerHTML='';
    ['fg-rec-nombre','fg-rec-fiscal','fg-rec-dir','fg-rec-email'].forEach(id=>{document.getElementById(id).value='';});
    FG_PED=null;const sp=document.getElementById('fg-pedido');if(sp)sp.value='';
    cargarFacturasGen();
  });
}
function fgAnular(id){
  const motivo=prompt(_t('pais.fg_motivo_anular'));if(!motivo)return;
  apiPost('/api/facturas-genericas/'+id+'/anular',{motivo:motivo}).then(res=>{
    showToast(res.success?_srv(res.message,'pais.fg_anulada'):_srv(res.error,'common.error'),res.success?'success':'error');
    cargarFacturasGen();
  });
}

/* ==========================================
   PAIS, MONEDA, ZONA HORARIA Y UNIDADES
   ========================================== */
function cargarRegion(){
  apiGet('/api/empresa/pais').then(res=>{
    if(!res||!res.success)return;
    const d=res.data;
    const txt=(id,v)=>{const el=document.getElementById(id);if(el)el.textContent=v;};
    txt('reg-pais',window.i18n.paisNombre(d.pais));
    txt('reg-moneda',d.moneda);
    txt('reg-moneda-cobro',d.moneda_cobro);
    txt('reg-factura',d.mexico?'CFDI 4.0 (SAT)':(d.factura_electronica?_t('pais.aviso_factura_local',{sistema:d.factura_electronica}):_t('pais.factura_generica_disponible')));
    const zona=document.getElementById('reg-zona');
    if(zona){zona.innerHTML='';(d.pais_detalle.zonas||[]).forEach(z=>{const o=document.createElement('option');o.value=z;o.textContent=z.replace(/_/g,' ');zona.appendChild(o);});zona.value=d.zona_horaria;}
    const un=document.getElementById('reg-unidades');if(un)un.value=d.unidades;
    const tasa=document.getElementById('reg-tasa');if(tasa)tasa.value=d.tasa_impuesto;
    txt('reg-tasa-label',_t('pais.tasa_de',{impuesto:d.impuesto}));
    const claveAviso=['pais','aviso_fiscal_'+d.pais].join('.');
    txt('reg-aviso-fiscal',d.pais_detalle.aviso_fiscal?_t(claveAviso):'');
    const priv=document.getElementById('reg-legal-priv');if(priv)priv.href=d.legal.paginas.privacidad;
    const term=document.getElementById('reg-legal-term');if(term)term.href=d.legal.paginas.terminos;
  });
}
function guardarRegion(){
  apiPut('/api/empresa/pais',{zona_horaria:document.getElementById('reg-zona').value,
    unidades:document.getElementById('reg-unidades').value,tasa_impuesto:document.getElementById('reg-tasa').value}).then(res=>{
    if(!res.success){showToast(_srv(res.error,'common.error'),'error');return;}
    try{sessionStorage.removeItem('lm_region');}catch(e){}
    window.i18n.region=null;
    showToast(_t('pais.region_guardada'),'success');
    cargarRegion();
  });
}

/* El usuario nuevo es siempre de la empresa de la sesion (antes la lista
   mostraba empresas de ejemplo). */
(function nombreEmpresaEnUsuario(){
  const pintar=()=>{const o=document.getElementById('usr-tenant-nombre');if(o)o.textContent=localStorage.getItem('empNombre')||'-';};
  if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',pintar);else pintar();
})();
