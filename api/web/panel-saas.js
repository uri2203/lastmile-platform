const API_BASE=window.location.origin;
const HEADERS={'X-Emp-Id': localStorage.getItem('lm-emp-id') || localStorage.getItem('empId') || '1','Content-Type':'application/json'};

let DB_TENANTS=[],DB_USUARIOS=[],DB_PEDIDOS=[],DB_SUSCRIPCIONES=[],DB_COBROS=[];
let chartRevenue=null,chartPlanes=null;
let COBRO_EN_LINEA=false;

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
    loadSection(sec);
  });
});

function toggleSidebar(){
  const sb=document.getElementById('sidebar');
  const mc=document.getElementById('mainContent');
  if(sb)sb.classList.toggle('collapsed');
  if(mc)mc.classList.toggle('expanded');
}

function getTheme(){try{return typeof ThemeManager!=='undefined'?ThemeManager.get():'dark';}catch(e){return 'dark';}}

/* ==========================================
   HELPERS
   ========================================== */
function statusBadge(s){
  const c={ACTIVA:'badge-success',PENDIENTE:'badge-warning',COMPLETADO:'badge-success',PAGADO:'badge-success',TRIAL:'badge-info',SUSPENDIDA:'badge-danger',CANCELADA:'badge-danger',EN_RUTA:'badge-info',ENTREGADO:'badge-success',CANCELADO:'badge-danger',admin:'badge-warning',operacion:'badge-info',chofer:'badge-success',cliente:'badge-gray',activo:'badge-success',inactivo:'badge-gray'};
  const labels={ACTIVA:'saas.estado_activo',PENDIENTE:'saas.filtro_pendiente',COMPLETADO:'saas.filtro_entregado',PAGADO:'saas.kpi_cobrado',TRIAL:'saas.kpi_trial',SUSPENDIDA:'saas.estado_suspendida',CANCELADA:'saas.kpi_canceladas',EN_RUTA:'saas.filtro_en_ruta',ENTREGADO:'saas.filtro_entregado',CANCELADO:'saas.filtro_cancelado',admin:'col_rol',operacion:'col_rol',chofer:'col_rol',cliente:'col_rol',activo:'saas.kpi_activos',inactivo:'saas.kpi_suspendidos'};
  const lbl=labels[s]&&labels[s]!=='col_rol'?window.i18n.t(labels[s]):window.i18n.estado(s);
  return '<span class="badge '+(c[s]||'badge-gray')+'">'+escHtml(lbl||s)+'</span>';
}
function planBadge(p){
  const c={STARTER:'badge-gray',PRO:'badge-info',ENTERPRISE:'badge-warning',Starter:'badge-gray',Pro:'badge-info',Enterprise:'badge-warning'};
  return '<span class="badge '+(c[p]||'badge-gray')+'">'+escHtml(p)+'</span>';
}
function formatCurrency(v){return window.i18n.formatMoney(v)}
function openModal(id){const m=document.getElementById(id);if(m)m.classList.add('show')}
function closeModal(id){const m=document.getElementById(id);if(m)m.classList.remove('show')}
function showToast(msg,type){
  const c=document.querySelector('.toast-container');if(!c)return;
  const t=document.createElement('div');t.className='toast toast-'+(type||'info');t.innerHTML='<i class="fas fa-'+(type==='success'?'check-circle':type==='error'?'exclamation-circle':'info-circle')+'"></i> '+escHtml(msg);
  c.appendChild(t);setTimeout(()=>t.remove(),3000);
}
function apiGet(path){return fetch(API_BASE+path,{headers:HEADERS}).then(r=>r.json()).catch(e=>({success:false,data:[],error:e.message}))}
function apiPost(path,data){return fetch(API_BASE+path,{method:'POST',headers:HEADERS,body:JSON.stringify(data)}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}
function apiDelete(path){return fetch(API_BASE+path,{method:'DELETE',headers:HEADERS}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}
function apiPut(path,data){return fetch(API_BASE+path,{method:'PUT',headers:HEADERS,body:JSON.stringify(data)}).then(r=>r.json()).catch(e=>({success:false,error:e.message}))}

function loadSection(sec){
  switch(sec){
    case 'dashboard': loadDashboard(); break;
    case 'tenants': loadTenants(); break;
    case 'usuarios': loadUsuarios(); break;
    case 'pedidos': loadPedidosGlobal(); break;
    case 'suscripciones': loadSuscripciones(); break;
    case 'cobros': loadCobros(); break;
    case 'licencias': loadLicencias(); break;
    case 'planes': loadPlanes(); break;
    case 'auditoria': loadAuditoria(); break;
  }
}

/* ==========================================
   DASHBOARD
   ========================================== */
function loadDashboard(){
  apiGet('/api/saas/global-stats').then(res=>{
    if(!res.success||!res.data)return;
    const d=res.data;
    const el=id=>document.getElementById(id);
    if(el('kpi-mrr'))el('kpi-mrr').textContent=formatCurrency(d.mrr);
    if(el('kpi-tenants'))el('kpi-tenants').textContent=d.empresas_activas+'/'+d.empresas_total;
    if(el('kpi-pedidos-mes'))el('kpi-pedidos-mes').textContent=d.pedidos_mes;
    if(el('kpi-sus'))el('kpi-sus').textContent=d.sus_activas;
    if(el('kpi-pagos-pend'))el('kpi-pagos-pend').textContent=formatCurrency(d.pagos_pend_monto);
  });

  apiGet('/api/saas/revenue-chart').then(res=>{
    if(!res.success||!res.data)return;
    initRevenueChart(res.data);
  });

  apiGet('/api/saas/tenants-chart').then(res=>{
    if(!res.success||!res.data)return;
    apiGet('/api/saas/planes').then(pl=>{window.SAAS_PLANES=(pl&&pl.data)||[];initPlanesChart(res.data);}).catch(()=>initPlanesChart(res.data));
  });

  apiGet('/api/saas/tenants').then(res=>{
    if(!res.data)return;
    // Metricas sin empresas de prueba (como el resto del dashboard).
    const sorted=[...res.data].filter(t=>t.EMP_ES_PRUEBA!=='S').sort((a,b)=>(b.TOTAL_PEDIDOS||0)-(a.TOTAL_PEDIDOS||0)).slice(0,5);
    const el=document.getElementById('topTenants');
    if(!el)return;
    el.innerHTML=sorted.map((t,i)=>{
      const color=['var(--accent)','var(--success)','var(--warning)','var(--danger)','#8b5cf6'][i%5];
      return '<div style="display:flex;align-items:center;gap:12px;padding:10px 0;border-bottom:1px solid var(--border-primary);">'+
        '<div class="avatar" style="background:'+color+'20;color:'+color+';">'+escHtml((t.EMP_NOMBRE||'?').substring(0,2).toUpperCase())+'</div>'+
        '<div style="flex:1;"><div style="font-size:12px;font-weight:500;">'+escHtml(t.EMP_NOMBRE||'-')+'</div><div style="font-size:10px;color:var(--text-muted);">'+escHtml(t.EMP_PLAN||'STARTER')+'</div></div>'+
        '<div style="text-align:right;"><div style="font-size:12px;font-weight:600;">'+(Number(t.TOTAL_PEDIDOS||0)||0)+'</div><div style="font-size:10px;color:var(--text-muted);">'+window.i18n.t('saas.col_pedidos')+'</div></div></div>';
    }).join('');
  });

  apiGet('/api/saas/audit').then(res=>{
    if(!res.data)return;
    const el=document.getElementById('recentActivity');
    if(!el)return;
    const items=res.data.slice(0,8);
    el.innerHTML=items.length?items.map(a=>{
      const color=a.AUD_ACCION==='LOGIN'?'var(--success)':a.AUD_ACCION==='DELETE'?'var(--danger)':'var(--accent)';
      return '<div style="display:flex;align-items:flex-start;gap:10px;padding:8px 0;border-bottom:1px solid var(--border-primary);">'+
        '<div style="width:6px;height:6px;border-radius:50%;background:'+color+';margin-top:5px;flex-shrink:0;"></div>'+
        '<div><div style="font-size:12px;">'+escHtml(a.AUD_ACCION||'')+'</div><div style="font-size:10px;color:var(--text-muted);">'+escHtml(_fmtDateTime(a.AUD_FECHA))+'</div></div></div>';
    }).join(''):'<div style="text-align:center;padding:20px;color:var(--text-muted);font-size:12px;">'+window.i18n.t('saas.actividad_reciente')+'</div>';
  });
}

function initRevenueChart(data){
  if(typeof Chart==='undefined')return;  // sin la libreria de graficas (CDN caido) el resto del panel sigue
  const ctx=document.getElementById('chartRevenue');
  if(!ctx||typeof Chart==='undefined')return;
  if(chartRevenue)chartRevenue.destroy();
  const isDark=getTheme()==='dark';
  const labels=data.map(d=>d.mes||d.MES||'');
  const totals=data.map(d=>parseFloat(d.total||d.TOTAL||0));
  const cobrados=data.map(d=>parseFloat(d.cobrado||d.COBRADO||0));
  chartRevenue=new Chart(ctx,{type:'bar',data:{labels,datasets:[{label:window.i18n.t('saas.col_total'),data:totals,backgroundColor:'rgba(99,102,241,0.5)',borderRadius:4},{label:window.i18n.t('saas.kpi_cobrado'),data:cobrados,backgroundColor:'rgba(16,185,129,0.5)',borderRadius:4}]},options:{responsive:true,scales:{y:{beginAtZero:true,ticks:{color:isDark?'#9ca3af':'#6b7280',font:{size:10}},grid:{color:isDark?'rgba(75,85,99,0.3)':'rgba(209,213,219,0.5)'}},x:{ticks:{color:isDark?'#9ca3af':'#6b7280',font:{size:10}},grid:{display:false}}},plugins:{legend:{labels:{color:isDark?'#9ca3af':'#6b7280',font:{size:11}}}}}});
}

function initPlanesChart(data){
  if(typeof Chart==='undefined')return;  // sin la libreria de graficas (CDN caido) el resto del panel sigue
  const ctx=document.getElementById('chartPlanes');
  if(!ctx||typeof Chart==='undefined')return;
  if(chartPlanes)chartPlanes.destroy();
  const isDark=getTheme()==='dark';
  chartPlanes=new Chart(ctx,{type:'doughnut',data:{labels:data.map(d=>{const id=d.plan_id||d.PLAN_ID||'';const pl=(window.SAAS_PLANES||[]).find(p=>String(p.PLAN_ID)===String(id));return pl?(pl.PLAN_NOMBRE||id):('Plan '+id);}),datasets:[{data:data.map(d=>parseInt(d.total||d.TOTAL||0)),backgroundColor:['#6366f1','#10b981','#f59e0b','#8b5cf6','#ef4444'],borderWidth:0}]},options:{responsive:true,plugins:{legend:{position:'bottom',labels:{color:isDark?'#9ca3af':'#6b7280',font:{size:11}}}}}});
}

/* ==========================================
   TENANTS
   ========================================== */
function loadTenants(){
  apiGet('/api/saas/tenants').then(res=>{
    if(!res.data)return;
    DB_TENANTS=res.data;
    const activos=DB_TENANTS.filter(t=>t.EMP_ESTATUS==='ACTIVA').length;
    const susp=DB_TENANTS.filter(t=>t.EMP_ESTATUS==='SUSPENDIDA').length;
    document.getElementById('t-activos').textContent=activos;
    document.getElementById('t-suspendidos').textContent=susp;
    document.getElementById('t-total').textContent=DB_TENANTS.length;
    renderTenants();
  });
  loadDatosPrueba();

  apiGet('/api/saas/suscripciones').then(res=>{
    if(!res.data)return;
    const trial=res.data.filter(s=>s.SUS_ESTADO==='TRIAL').length;
    document.getElementById('t-trial').textContent=trial;
  });
}

function renderTenants(){
  const search=(document.getElementById('tenantSearch').value||'').toLowerCase();
  const statusFilter=document.getElementById('tenantStatusFilter').value;
  const soloPrueba=!!(document.getElementById('tenantSoloPrueba')||{}).checked;
  let filtered=DB_TENANTS.filter(t=>{
    const nombre=(t.EMP_NOMBRE||'').toLowerCase();
    const matchSearch=!search||nombre.includes(search);
    const matchStatus=!statusFilter||t.EMP_ESTATUS===statusFilter;
    return matchSearch&&matchStatus&&(!soloPrueba||t.EMP_ES_PRUEBA==='S');
  });
  const tbody=document.getElementById('tenantsTableBody');
  if(!tbody)return;
  tbody.innerHTML=filtered.map(t=>{
    const id=t.EMP_ID;
    const estatus=t.EMP_ESTATUS||'ACTIVA';
    return '<tr class="tenant-row" onclick="viewTenant('+id+')">'+
      '<td>#'+id+'</td>'+
      '<td><div style="display:flex;align-items:center;gap:8px;"><div class="avatar" style="background:var(--accent-bg);color:var(--accent);">'+escHtml((t.EMP_NOMBRE||'?').substring(0,2).toUpperCase())+'</div><div><div style="font-weight:500;">'+escHtml(t.EMP_NOMBRE||'-')+pruebaBadge(t)+'</div><div style="font-size:10px;color:var(--text-muted);">'+escHtml(t.EMP_EMAIL||'')+'</div></div></div></td>'+
      '<td>'+planBadge(t.EMP_PLAN||'STARTER')+'</td>'+
      '<td style="font-weight:500;">'+(Number(t.TOTAL_PEDIDOS||0)||0)+'</td>'+
      '<td>'+(Number(t.TOTAL_CHOFERES||0)||0)+'</td>'+
      '<td>'+(Number(t.TOTAL_CLIENTES||0)||0)+'</td>'+
      '<td>'+statusBadge(estatus)+'</td>'+
      '<td><div style="display:flex;gap:4px;" onclick="event.stopPropagation()">'+
        '<button class="btn btn-ghost btn-sm" onclick="entrarComo({emp_id:'+id+'})" title="'+escHtml(_t('saas.prueba.entrar_como'))+'" aria-label="'+escHtml(_t('saas.prueba.entrar_como'))+'" data-entrar-como-emp="'+id+'"><i class="fas fa-user-secret" style="font-size:10px;"></i></button>'+
        '<button class="btn btn-ghost btn-sm" onclick="editTenant('+id+')" title="'+_t('common.edit')+'"><i class="fas fa-pen" style="font-size:10px;"></i></button>'+
        (estatus==='ACTIVA'?'<button class="btn btn-ghost btn-sm" onclick="suspendTenant('+id+')" title="'+escHtml(_t('saas.suspender'))+'" aria-label="'+escHtml(_t('saas.suspender'))+'" data-suspender="'+id+'" style="color:var(--warning);"><i class="fas fa-pause" style="font-size:10px;"></i></button>':
        '<button class="btn btn-ghost btn-sm" onclick="activateTenant('+id+')" title="'+escHtml(_t('saas.activar'))+'" aria-label="'+escHtml(_t('saas.activar'))+'" data-activar="'+id+'" style="color:var(--success);"><i class="fas fa-play" style="font-size:10px;"></i></button>')+
      '</div></td></tr>';
  }).join('');
}

function createTenant(){
  const data={
    nombre:document.getElementById('nt-nombre').value.trim(),
    rfc:document.getElementById('nt-rfc').value.trim(),
    email:document.getElementById('nt-email').value.trim(),
    telefono:document.getElementById('nt-telefono').value.trim(),
    plan:document.getElementById('nt-plan').value,
    admin_user:document.getElementById('nt-user').value.trim()||'admin',
    admin_pass:document.getElementById('nt-pass').value
  };
  if(!data.nombre){showToast(window.i18n.t('saas.modal_empresa_nombre'),'error');return;}
  apiPost('/api/saas/tenants',data).then(res=>{
    if(res.success){
      showToast(_srv(res.message,'common.success'),'success');
      closeModal('modalNuevoTenant');
      loadTenants();
      document.getElementById('nt-nombre').value='';
      document.getElementById('nt-rfc').value='';
      document.getElementById('nt-email').value='';
      document.getElementById('nt-telefono').value='';
    }else{
      showToast(_srv(res.error,'common.error'),'error');
    }
  });
}

function editTenant(id){
  const t=DB_TENANTS.find(x=>x.EMP_ID===id);
  if(!t)return;
  document.getElementById('et-id').value=id;
  document.getElementById('et-nombre').value=t.EMP_NOMBRE||'';
  document.getElementById('et-rfc').value=t.EMP_RFC||'';
  document.getElementById('et-email').value=t.EMP_EMAIL||'';
  document.getElementById('et-telefono').value=t.EMP_TELEFONO||'';
  document.getElementById('et-plan').value=t.EMP_PLAN||'STARTER';
  document.getElementById('et-estatus').value=t.EMP_ESTATUS||'ACTIVA';
  openModal('modalEditarTenant');
}

function updateTenant(){
  const id=document.getElementById('et-id').value;
  apiPut('/api/saas/tenants/'+id,{
    nombre:document.getElementById('et-nombre').value.trim(),
    rfc:document.getElementById('et-rfc').value.trim(),
    email:document.getElementById('et-email').value.trim(),
    telefono:document.getElementById('et-telefono').value.trim(),
    plan:document.getElementById('et-plan').value,
    estatus:document.getElementById('et-estatus').value
  }).then(res=>{
    if(res.success){
      showToast(window.i18n.t('saas.btn_guardar')+' '+window.i18n.t('saas.modal_editar_tenant'),'success');
      closeModal('modalEditarTenant');
      loadTenants();
    }else{
      showToast(_srv(res.error,'common.error'),'error');
    }
  });
}

function suspendTenant(id){
  if(!confirm(_t('saas.confirmar_suspender_empresa',{id:id})))return;
  apiPost('/api/saas/tenants/'+id+'/suspend',{}).then(res=>{
    if(res.success){showToast(_t('saas.empresa_suspendida'),'success');loadTenants();}
    else showToast(_srv(res.error,'common.error'),'error');
  });
}

function activateTenant(id){
  apiPost('/api/saas/tenants/'+id+'/activate',{}).then(res=>{
    if(res.success){showToast(_t('saas.empresa_activada'),'success');loadTenants();}
    else showToast(_srv(res.error,'common.error'),'error');
  });
}

/* ==========================================
   MONITOREO DE LICENCIAS
   ========================================== */
let DB_LICENCIAS=[];
function licEstadoBadge(e){
  const c={ACTIVA:'badge-success',TRIAL:'badge-info',MOROSA:'badge-warning',LICENCIA_VENCIDA:'badge-danger',LICENCIA_SUSPENDIDA:'badge-danger',SIN_SUSCRIPCION:'badge-gray',CANCELADA:'badge-danger',CUENTA_NO_ACTIVA:'badge-warning'};
  const l={ACTIVA:_t('saas.estado_activo'),TRIAL:_t('estado.TRIAL'),MOROSA:_t('saas.lic_morosa'),LICENCIA_VENCIDA:_t('saas.lic_vencida'),LICENCIA_SUSPENDIDA:_t('saas.lic_suspendida'),SIN_SUSCRIPCION:_t('ajs.sin_suscripcion'),CANCELADA:_t('estado.CANCELADA'),CUENTA_NO_ACTIVA:_t('saas.no_activa')};
  return '<span class="badge '+(c[e]||'badge-gray')+'">'+(l[e]||e)+'</span>';
}
function loadLicencias(){
  apiGet('/api/saas/licencias/monitor').then(res=>{
    if(!res.success||!res.data){showToast(_srv(res.error, 'saas.error_cargando_licencias'),'error');return;}
    DB_LICENCIAS=res.data.licencias||[];
    const r=res.data.resumen||{};
    const el=id=>document.getElementById(id);
    if(el('lic-activas'))el('lic-activas').textContent=r.activas||0;
    if(el('lic-trial'))el('lic-trial').textContent=r.trial||0;
    if(el('lic-morosas'))el('lic-morosas').textContent=r.morosas||0;
    if(el('lic-vencidas'))el('lic-vencidas').textContent=r.vencidas||0;
    if(el('lic-suspendidas'))el('lic-suspendidas').textContent=r.suspendidas||0;
    if(el('lic-bloqueadas'))el('lic-bloqueadas').textContent=r.bloqueadas||0;
    renderLicencias();
  });
}
function renderLicencias(){
  const search=(document.getElementById('licSearch')?document.getElementById('licSearch').value:'').toLowerCase();
  const filtro=document.getElementById('licEstadoFilter')?document.getElementById('licEstadoFilter').value:'';
  const filtered=DB_LICENCIAS.filter(l=>{
    const nombre=(l.EMP_NOMBRE||'').toLowerCase();
    return (!search||nombre.includes(search))&&(!filtro||l.ESTADO_LICENCIA===filtro);
  });
  const tbody=document.getElementById('licenciasTableBody');
  if(!tbody)return;
  if(!filtered.length){tbody.innerHTML='<tr><td colspan="9" style="text-align:center;padding:24px;color:var(--text-muted);">'+_t('saas.sin_licencias')+'</td></tr>';return;}
  tbody.innerHTML=filtered.map(l=>{
    const dias=l.DIAS_RESTANTES;
    const diasTxt=dias===null||dias===undefined?'—':(dias<0?dias+' d (vencida)':dias+' d');
    const diasColor=dias===null||dias===undefined?'':(dias<0?'color:var(--danger);font-weight:600;':(dias<=7?'color:var(--warning);font-weight:600;':''));
    const bloqueo=l.ACCESO_BLOQUEADO?'<span class="badge badge-danger">Bloqueado</span>':'<span class="badge badge-success">OK</span>';
    const vence=l.SUS_FECHA_FIN?_fmtDate(String(l.SUS_FECHA_FIN).substring(0,10)):'—';
    const morosaBadge=l.MOROSA?' <span class="badge badge-warning">Mora</span>':'';
    return '<tr>'+
      '<td style="padding:10px 12px;">#'+l.EMP_ID+'</td>'+
      '<td style="padding:10px 12px;"><div style="font-weight:500;">'+escHtml(l.EMP_NOMBRE||'-')+'</div><div style="font-size:10px;color:var(--text-muted);">'+escHtml(l.EMP_EMAIL||'')+'</div></td>'+
      '<td style="padding:10px 12px;">'+planBadge(l.PLAN_NOMBRE||l.EMP_PLAN||'STARTER')+'</td>'+
      '<td style="padding:10px 12px;">'+licEstadoBadge(l.ESTADO_LICENCIA)+morosaBadge+'</td>'+
      '<td style="padding:10px 12px;">'+escHtml(vence)+'</td>'+
      '<td style="padding:10px 12px;'+diasColor+'">'+diasTxt+'</td>'+
      '<td style="padding:10px 12px;">'+(l.ULTIMO_COBRO_FECHA?escHtml(_fmtDate(String(l.ULTIMO_COBRO_FECHA).substring(0,10)))+' ('+escHtml(_estado(l.ULTIMO_COBRO_ESTADO||'?'))+')':'—')+'</td>'+
      '<td style="padding:10px 12px;text-align:center;">'+bloqueo+'</td>'+
      '<td style="padding:10px 12px;"><div style="display:flex;gap:4px;">'+
        (l.EMP_ESTATUS==='ACTIVA'
          ?'<button class="btn btn-ghost btn-sm" onclick="suspendLicencia('+l.EMP_ID+')" title="Suspender licencia" style="color:var(--warning);"><i class="fas fa-ban" style="font-size:10px;"></i></button>'
          :'<button class="btn btn-ghost btn-sm" onclick="activarLicencia('+l.EMP_ID+')" title="Activar licencia" style="color:var(--success);"><i class="fas fa-play" style="font-size:10px;"></i></button>')+
        '<button class="btn btn-ghost btn-sm" onclick="viewTenant('+l.EMP_ID+')" title="Detalle"><i class="fas fa-eye" style="font-size:10px;"></i></button>'+
      '</div></td></tr>';
  }).join('');
}
function suspendLicencia(id){
  if(!confirm(_t('saas.confirmar_suspender', { id: id })))return;
  apiPost('/api/saas/tenants/'+id+'/suspend',{}).then(res=>{
    if(res.success){showToast('Licencia suspendida','success');loadLicencias();}
    else showToast(_srv(res.error, 'common.error'),'error');
  });
}
function activarLicencia(id){
  apiPost('/api/saas/tenants/'+id+'/activate',{}).then(res=>{
    if(res.success){showToast('Licencia activada','success');loadLicencias();}
    else showToast(_srv(res.error, 'common.error'),'error');
  });
}

function viewTenant(id){
  apiGet('/api/saas/tenants/'+id).then(res=>{
    if(!res.success||!res.data){showToast(window.i18n.t('common.error'),'error');return;}
    const t=res.data;
    document.getElementById('dt-title').textContent=t.EMP_NOMBRE||'Tenant #'+id;
    const body=document.getElementById('dt-body');
    const plan=t.suscripcion?{nombre:t.suscripcion.PLAN_NOMBRE,precio:t.suscripcion.PLAN_PRECIO_MENSUAL}:{nombre:t.EMP_PLAN,precio:0};
    body.innerHTML='<div style="padding:24px;">'+
      '<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px;">'+
        '<div style="text-align:center;padding:16px;background:var(--bg-primary);border-radius:8px;border:1px solid var(--border-primary);"><div style="font-size:22px;font-weight:700;color:var(--accent);">'+(Number(t.TOTAL_PEDIDOS||0)||0)+'</div><div style="font-size:10px;color:var(--text-muted);">'+window.i18n.t('saas.col_pedidos')+'</div></div>'+
        '<div style="text-align:center;padding:16px;background:var(--bg-primary);border-radius:8px;border:1px solid var(--border-primary);"><div style="font-size:22px;font-weight:700;color:var(--success);">'+(Number(t.TOTAL_CHOFERES||0)||0)+'</div><div style="font-size:10px;color:var(--text-muted);">'+window.i18n.t('saas.col_choferes')+'</div></div>'+
        '<div style="text-align:center;padding:16px;background:var(--bg-primary);border-radius:8px;border:1px solid var(--border-primary);"><div style="font-size:22px;font-weight:700;color:var(--warning);">'+(Number(t.TOTAL_CLIENTES||0)||0)+'</div><div style="font-size:10px;color:var(--text-muted);">'+window.i18n.t('saas.col_clientes')+'</div></div>'+
        '<div style="text-align:center;padding:16px;background:var(--bg-primary);border-radius:8px;border:1px solid var(--border-primary);"><div style="font-size:22px;font-weight:700;color:#8b5cf6;">'+(Number(t.TOTAL_USUARIOS||0)||0)+'</div><div style="font-size:10px;color:var(--text-muted);">'+window.i18n.t('saas.usuarios_titulo')+'</div></div>'+
      '</div>'+
      '<div style="display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-bottom:20px;">'+
        '<div><h4 style="font-size:12px;font-weight:600;margin-bottom:8px;">'+window.i18n.t('saas.config_nombre')+'</h4>'+
          '<div style="font-size:12px;line-height:2;color:var(--text-secondary);">'+
            '<div><span style="color:var(--text-muted);">RFC:</span> '+escHtml(t.EMP_RFC||'-')+'</div>'+
            '<div><span style="color:var(--text-muted);">'+window.i18n.t('saas.col_email')+':</span> '+escHtml(t.EMP_EMAIL||'-')+'</div>'+
            '<div><span style="color:var(--text-muted);">'+window.i18n.t('saas.modal_telefono')+':</span> '+escHtml(t.EMP_TELEFONO||'-')+'</div>'+
            '<div><span style="color:var(--text-muted);">'+window.i18n.t('saas.col_plan')+':</span> '+planBadge(t.EMP_PLAN||'STARTER')+' ('+formatCurrency(plan.precio)+'/'+window.i18n.t('saas.kpi_pagos_pend').replace('.','').toLowerCase()+')</div>'+
            '<div><span style="color:var(--text-muted);">'+window.i18n.t('saas.col_estado')+':</span> '+statusBadge(t.EMP_ESTATUS)+'</div>'+
          '</div></div>'+
        '<div><h4 style="font-size:12px;font-weight:600;margin-bottom:8px;">'+window.i18n.t('saas.usuarios_titulo')+'</h4>'+
          (t.usuarios||[]).map(u=>'<div style="display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid var(--border-primary);">'+
            '<div class="avatar" style="background:var(--accent-bg);color:var(--accent);width:24px;height:24px;font-size:9px;">'+escHtml((u.USU_NOMBRE||'?').substring(0,2).toUpperCase())+'</div>'+
            '<div style="flex:1;"><div style="font-size:12px;font-weight:500;">'+escHtml(u.USU_NOMBRE||'-')+'</div><div style="font-size:10px;color:var(--text-muted);">'+escHtml(u.USU_USUARIO||'')+'</div></div>'+
            statusBadge(u.USU_ROL||'')+
          '</div>').join('')+
        '</div>'+
      '</div>'+
      (t.pagos_recientes&&t.pagos_recientes.length?'<h4 style="font-size:12px;font-weight:600;margin-bottom:8px;">'+window.i18n.t('saas.cobros_titulo')+'</h4>'+
        '<table><thead><tr><th>'+window.i18n.t('saas.col_fecha')+'</th><th>'+window.i18n.t('saas.col_total')+'</th><th>'+window.i18n.t('saas.col_estado')+'</th></tr></thead><tbody>'+
        t.pagos_recientes.map(p=>'<tr><td>'+escHtml(p.COB_FECHA_COBRO?_fmtDateTime(p.COB_FECHA_COBRO):'-')+'</td><td style="font-weight:500;color:var(--success);">'+formatCurrency(p.COB_MONTO)+'</td><td>'+statusBadge(p.COB_ESTATUS||'PENDIENTE')+'</td></tr>').join('')+
        '</tbody></table>':'')+
      '</div>';
    openModal('modalDetalleTenant');
  });
}

/* ==========================================
   USUARIOS
   ========================================== */
function loadUsuarios(){
  apiGet('/api/saas/all-users').then(res=>{
    if(!res.data)return;
    DB_USUARIOS=res.data;
    renderUsuarios();
  });
}

function renderUsuarios(){
  const search=(document.getElementById('userSearch').value||'').toLowerCase();
  const rolFilter=document.getElementById('userRolFilter').value;
  let filtered=DB_USUARIOS.filter(u=>{
    const nombre=(u.USU_NOMBRE||'').toLowerCase();
    const usuario=(u.USU_USUARIO||'').toLowerCase();
    const matchSearch=!search||nombre.includes(search)||usuario.includes(search);
    const matchRol=!rolFilter||u.USU_ROL===rolFilter;
    return matchSearch&&matchRol;
  });
  const tbody=document.getElementById('usuariosTableBody');
  if(!tbody)return;
  tbody.innerHTML=filtered.map(u=>{
    const activo=u.USU_ACTIVO==='S';
    return '<tr>'+
      '<td>#'+u.USU_ID+'</td>'+
      '<td><div style="display:flex;align-items:center;gap:8px;"><div class="avatar" style="background:var(--accent-bg);color:var(--accent);">'+escHtml((u.USU_NOMBRE||'?').substring(0,2).toUpperCase())+'</div><span style="font-weight:500;">'+escHtml(u.USU_NOMBRE||'-')+'</span></div></td>'+
      '<td>'+escHtml(u.USU_USUARIO||'-')+'</td>'+
      '<td><span class="badge badge-gray">'+escHtml(_estado(u.USU_ROL||''))+'</span></td>'+
      '<td style="font-size:12px;">'+escHtml(u.EMP_NOMBRE||'-')+pruebaBadge(u)+'</td>'+
      '<td style="font-size:12px;">'+escHtml(u.USU_EMAIL||'-')+'</td>'+
      '<td>'+(activo?statusBadge('activo'):statusBadge('inactivo'))+'</td>'+
      '<td>'+(activo&&u.USU_ROL!=='superadmin'?'<button class="btn btn-ghost btn-sm" onclick="entrarComo({usu_id:'+Number(u.USU_ID)+'})" data-entrar-como-usu="'+Number(u.USU_ID)+'"><i class="fas fa-user-secret" style="font-size:10px;"></i> '+escHtml(_t('saas.prueba.entrar_como'))+'</button>':'')+'</td></tr>';
  }).join('');
}

/* ==========================================
   PEDIDOS GLOBAL
   ========================================== */
function loadPedidosGlobal(){
  apiGet('/api/saas/all-pedidos').then(res=>{
    if(!res.data)return;
    DB_PEDIDOS=res.data;
    const tenants=[...new Set(DB_PEDIDOS.map(p=>p.EMP_NOMBRE).filter(Boolean))];
    const sel=document.getElementById('pedGlobalTenant');
    if(sel){
      const current=sel.value;
      sel.innerHTML='<option value="">'+window.i18n.t('saas.filtro_todos_tenants')+'</option>'+tenants.map(t=>'<option value="'+escHtml(t)+'">'+escHtml(t)+'</option>').join('');
      sel.value=current;
    }
    renderPedidosGlobal();
  });
}

function renderPedidosGlobal(){
  const search=(document.getElementById('pedGlobalSearch').value||'').toLowerCase();
  const tenantFilter=document.getElementById('pedGlobalTenant').value;
  const statusFilter=document.getElementById('pedGlobalStatus').value;
  let filtered=DB_PEDIDOS.filter(p=>{
    const matchSearch=!search||(p.PED_NUMERO||'').toLowerCase().includes(search)||(p.PED_CLIENTE_NOMBRE||'').toLowerCase().includes(search);
    const matchTenant=!tenantFilter||p.EMP_NOMBRE===tenantFilter;
    const matchStatus=!statusFilter||p.PED_ESTADO===statusFilter;
    return matchSearch&&matchTenant&&matchStatus;
  }).slice(0,50);
  const tbody=document.getElementById('pedidosGlobalBody');
  if(!tbody)return;
  tbody.innerHTML=filtered.map(p=>'<tr>'+
    '<td style="font-weight:500;">#'+escHtml(p.PED_NUMERO||p.PED_ID)+'</td>'+
    '<td style="font-size:12px;">'+escHtml(p.EMP_NOMBRE||'-')+'</td>'+
    '<td>'+escHtml(p.PED_CLIENTE_NOMBRE||'-')+'</td>'+
    '<td style="font-size:12px;">'+escHtml(p.PED_DESTINO_DIR||'')+'</td>'+
    '<td>'+statusBadge((p.PED_ESTADO||'').toLowerCase())+'</td>'+
    '<td style="font-size:11px;">'+escHtml(_fmtDateTime(p.PED_FECHA_PEDIDO))+'</td>'+
    '<td style="font-weight:500;">'+formatCurrency(p.PED_COSTO_TOTAL||p.PED_TOTAL||0)+'</td>'+
  '</tr>').join('');
}

/* ==========================================
   SUSCRIPCIONES
   ========================================== */
function loadSuscripciones(){
  apiGet('/api/saas/suscripciones').then(res=>{
    if(!res.data)return;
    DB_SUSCRIPCIONES=res.data;
    const activas=DB_SUSCRIPCIONES.filter(s=>s.SUS_ESTADO==='ACTIVA').length;
    const trial=DB_SUSCRIPCIONES.filter(s=>s.SUS_ESTADO==='TRIAL').length;
    const pausadas=DB_SUSCRIPCIONES.filter(s=>s.SUS_ESTADO==='PAUSADA').length;
    const canceladas=DB_SUSCRIPCIONES.filter(s=>s.SUS_ESTADO==='CANCELADA').length;
    document.getElementById('s-activas').textContent=activas;
    document.getElementById('s-trial').textContent=trial;
    document.getElementById('s-pausadas').textContent=pausadas;
    document.getElementById('s-canceladas').textContent=canceladas;
    renderSuscripciones();
  });
}

function renderSuscripciones(){
  const tbody=document.getElementById('suscripcionesBody');
  if(!tbody)return;
  tbody.innerHTML=DB_SUSCRIPCIONES.map(s=>'<tr>'+
    '<td style="font-weight:500;">'+escHtml(s.EMP_NOMBRE||'-')+'</td>'+
    '<td>'+planBadge(s.PLAN_NOMBRE||'')+'</td>'+
    '<td style="font-weight:500;">'+formatCurrency(s.PLAN_PRECIO_MENSUAL||0)+'/'+window.i18n.t('saas.kpi_pagos_pend').split('.')[0].toLowerCase()+'</td>'+
    '<td>'+statusBadge(s.SUS_ESTADO||'')+'</td>'+
    '<td style="font-size:11px;">'+escHtml(s.SUS_FECHA_INICIO?_fmtDate(String(s.SUS_FECHA_INICIO).substring(0,10)):'-')+'</td>'+
    '<td style="font-size:11px;">'+escHtml(s.SUS_FECHA_PROXIMO_COBRO?_fmtDate(String(s.SUS_FECHA_PROXIMO_COBRO).substring(0,10)):'-')+'</td>'+
    '<td><div style="display:flex;gap:4px;">'+
      '<button class="btn btn-ghost btn-sm" onclick="showToast(\''+window.i18n.t('saas.col_detalle')+' '+s.SUS_ID+'\',\'info\')" title="'+window.i18n.t('common.view')+'"><i class="fas fa-eye" style="font-size:10px;"></i></button>'+
    '</div></td>'+
  '</tr>').join('');
}

/* ==========================================
   COBROS
   ========================================== */
function loadCobros(){
  apiGet('/api/saas/cobros/resumen').then(res=>{
    if(!res.success||!res.data)return;
    const d=res.data;
    document.getElementById('c-cobrado').textContent=formatCurrency(d.COBRADO);
    document.getElementById('c-pendiente').textContent=formatCurrency(d.PENDIENTE);
    document.getElementById('c-vencido').textContent=formatCurrency(d.VENCIDO);
    document.getElementById('c-total-cobros').textContent=d.TOTAL_COBROS||0;
  });

  apiGet('/api/saas/cobros').then(res=>{
    if(!res.data)return;
    DB_COBROS=res.data;
    renderCobros();
  });
}

function renderCobros(){
  const tbody=document.getElementById('cobrosBody');
  if(!tbody)return;
  tbody.innerHTML=DB_COBROS.map(c=>'<tr>'+
    '<td>#'+c.COB_ID+'</td>'+
    '<td style="font-weight:500;">'+escHtml(c.EMP_NOMBRE||'-')+'</td>'+
    '<td>'+planBadge(c.PLAN_NOMBRE||'')+'</td>'+
    '<td style="font-weight:500;color:var(--success);">'+formatCurrency(c.COB_MONTO||0)+'</td>'+
    '<td style="font-size:12px;">'+escHtml(c.COB_CONCEPTO||'-')+'</td>'+
    '<td style="font-size:12px;">'+escHtml(c.COB_METODO_PAGO||'-')+'</td>'+
    '<td>'+statusBadge(c.COB_ESTATUS||'PENDIENTE')+'</td>'+
    '<td style="font-size:11px;">'+escHtml(_fmtDateTime(c.COB_FECHA_COBRO))+'</td>'+
  '</tr>').join('');
}

/* ==========================================
   PLANES
   ========================================== */
function loadPlanes(){
  // Si Stripe o Mercado Pago estan configurados, las tarjetas lo dicen.
  apiGet('/api/billing/planes').then(r=>{
    const x=(r&&r.data&&r.data[0])||{};
    const antes=COBRO_EN_LINEA;
    COBRO_EN_LINEA=!!(x.stripe_available||x.mp_available);
    if(antes!==COBRO_EN_LINEA&&window.__ultimosPlanes)renderPlanes(window.__ultimosPlanes);
  });
  apiGet('/api/saas/planes').then(res=>{
    if(!res.data||!res.data.length){
      apiGet('/api/billing/planes').then(res2=>{
        if(res2.data)renderPlanes(res2.data);
      });
      return;
    }
    renderPlanes(res.data);
    loadPreciosMoneda();
  }).catch(()=>{
    apiGet('/api/billing/planes').then(res=>{
      if(res.data)renderPlanes(res.data);
    });
  });
}

function renderPlanes(planes){
  window.__ultimosPlanes=planes;
  const el=document.getElementById('planesContainer');
  if(!el)return;
  el.innerHTML=planes.map(p=>{
    const price=p.price_mxn||p.PLAN_PRECIO_MENSUAL||0;
    // null = ilimitado (fuente unica: SAAS_PLANES)
    const lim=(a,b)=>{const v=(a!==undefined?a:b);return (v===null||v===undefined)?'∞':window.i18n.formatNumber(Number(v));};
    const maxU=lim(p.max_usuarios,p.PLAN_MAX_USUARIOS);
    const maxC=lim(p.max_choferes,p.PLAN_MAX_CHOFERES);
    const maxP=lim(p.max_pedidos_mes,p.PLAN_MAX_ENVIOS_MES);
    const features=(typeof p.features==='string'?p.features.split(' '):p.features)||[];
    return '<div class="card" style="text-align:center;">'+
      '<div style="width:48px;height:48px;background:var(--accent-bg);border-radius:12px;display:flex;align-items:center;justify-content:center;margin:0 auto 12px;"><i class="fas fa-'+(p.id==='ENTERPRISE'||p.PLAN_ID===3?'crown':'bolt')+'" style="color:var(--accent);font-size:18px;"></i></div>'+
      '<h3 style="font-size:16px;font-weight:600;margin-bottom:4px;">'+escHtml(p.name||p.PLAN_NOMBRE||'')+'</h3>'+
      '<div style="font-size:28px;font-weight:700;color:var(--accent);margin:8px 0;">'+formatCurrency(price)+'<span style="font-size:12px;color:var(--text-muted);font-weight:400;">'+_t('ui.por_mes')+'</span></div>'+
      '<div style="font-size:12px;color:var(--text-muted);margin-bottom:16px;">'+maxP+' '+window.i18n.t('saas.kpi_pedidos_mes').toLowerCase()+'</div>'+
      '<div style="text-align:left;font-size:12px;color:var(--text-secondary);line-height:2.4;padding:0 16px;">'+
        '<div><i class="fas fa-check" style="color:var(--success);margin-right:8px;font-size:10px;"></i> '+maxU+' '+_t('saas.nav_usuarios')+'</div>'+
        '<div><i class="fas fa-check" style="color:var(--success);margin-right:8px;font-size:10px;"></i> '+maxC+' '+window.i18n.t('saas.col_choferes').toLowerCase()+'</div>'+
        (Array.isArray(features)?features.slice(0,3).map(f=>'<div><i class="fas fa-check" style="color:var(--success);margin-right:8px;font-size:10px;"></i> '+f.replace(/_/g,' ')+'</div>').join(''):'')+
      '</div>'+
      (p.PLAN_ID?'<button class="btn btn-ghost btn-sm" style="margin-top:12px;" onclick="editarPlan('+parseInt(p.PLAN_ID)+')"><i class="fas fa-pen" style="font-size:10px;"></i> '+_t('saas.editar_precio_limites')+'</button>':'')+
      // (Antes, sin parentesis, el ternario se tragaba la tarjeta entera y solo
      // quedaba el icono con "Cobrado".)
      '<div style="margin-top:16px;padding-top:16px;border-top:1px solid var(--border-primary);font-size:11px;color:var(--text-muted);">'+
        ((COBRO_EN_LINEA||p.stripe_available||p.mp_available)?'<i class="fas fa-credit-card" style="color:var(--success);margin-inline-end:4px;"></i> '+escHtml(_t('saas.cobro_en_linea_activo')):'<i class="fas fa-info-circle" style="color:var(--text-muted);margin-inline-end:4px;"></i> '+escHtml(_t('saas.cobro_en_linea_pendiente')))+
      '</div></div>';
  }).join('');
}

/* Edicion de un plan (fuente unica de limites). Vacio = ilimitado. */
function editarPlan(planId){
  apiGet('/api/saas/planes/'+planId).then(res=>{
    const p=res.data;if(!p)return;
    const pedir=(txt,v)=>{const r=prompt(txt+' '+_t('saas.vacio_ilimitado'),v===null||v===undefined?'':v);return r===null?undefined:r.trim();};
    const precio=prompt(_t('saas.precio_mensual_mxn', { plan: p.PLAN_NOMBRE }),p.PLAN_PRECIO_MENSUAL);if(precio===null)return;
    const cho=pedir(_t('saas.maximo_choferes'),p.PLAN_MAX_CHOFERES);if(cho===undefined)return;
    const ped=pedir(_t('saas.maximo_pedidos_mes'),p.PLAN_MAX_ENVIOS_MES);if(ped===undefined)return;
    const usu=pedir(_t('saas.maximo_usuarios_panel'),p.PLAN_MAX_USUARIOS);if(usu===undefined)return;
    apiPut('/api/saas/planes/'+planId,{precio:precio,max_choferes:cho===''?null:cho,max_pedidos_mes:ped===''?null:ped,max_usuarios:usu===''?null:usu}).then(r=>{
      if(r.success){showToast(_t('ajs.plan_actualizado'),'success');loadPlanes();}
      else showToast(_srv(r.error, 'common.error'),'error');
    });
  });
}

/* ==========================================
   AUDITORIA
   ========================================== */
function loadAuditoria(){
  apiGet('/api/saas/audit').then(res=>{
    if(!res.data)return;
    const tbody=document.getElementById('auditBody');
    if(!tbody)return;
    tbody.innerHTML=res.data.map(a=>'<tr>'+
      '<td>#'+a.AUD_ID+'</td>'+
      '<td style="font-size:12px;">'+escHtml(a.EMP_NOMBRE||'-')+'</td>'+
      '<td style="font-size:12px;">'+escHtml(a.AUD_USUARIO||'-')+'</td>'+
      '<td><span class="badge badge-info">'+escHtml(a.AUD_ACCION||'-')+'</span></td>'+
      '<td style="font-size:12px;">'+escHtml(a.AUD_TABLA||'-')+'</td>'+
      '<td style="font-size:11px;max-width:200px;overflow:hidden;text-overflow:ellipsis;">'+escHtml(a.AUD_DETALLE||'-')+'</td>'+
      '<td style="font-size:11px;">'+escHtml(_fmtDateTime(a.AUD_FECHA))+'</td>'+
    '</tr>').join('');
  });
}

/* ==========================================
   GLOBAL SEARCH
   ========================================== */
function globalSearchFn(){
  const q=(document.getElementById('globalSearch').value||'').toLowerCase().trim();
  if(!q)return;
  if(DB_TENANTS.length){
    const match=DB_TENANTS.find(t=>(t.EMP_NOMBRE||'').toLowerCase().includes(q));
    if(match){
      document.querySelectorAll('.nav-item').forEach(n=>n.classList.remove('active'));
      document.querySelectorAll('.section').forEach(s=>s.classList.remove('active'));
      document.querySelector('.nav-item[data-section="tenants"]').classList.add('active');
      document.getElementById('section-tenants').classList.add('active');
      document.getElementById('tenantSearch').value=q;
      renderTenants();
    }
  }
}

/* ==========================================
   REFRESH
   ========================================== */
function refreshAll(){
  showToast(window.i18n.t('saas.refresh')+'...','info');
  const active=document.querySelector('.nav-item.active');
  if(active)loadSection(active.getAttribute('data-section'));
  setTimeout(()=>showToast(window.i18n.t('saas.refresh'),'success'),600);
}

/* ==========================================
   SUPPORT TICKETS
   ========================================== */
async function loadSaasTickets() {
  try {
    const r = await fetch(API_BASE + '/api/tickets', { headers: HEADERS });
    const data = await r.json();
    if (!data.success) return;
    const tickets = data.tickets || [];
    // Update KPIs
    const abiertos = tickets.filter(t => t.TICKET_ESTADO === 'ABIERTO').length;
    const progreso = tickets.filter(t => t.TICKET_ESTADO === 'EN_PROCESO').length;
    const cerrados = tickets.filter(t => ['RESUELTO','CERRADO'].includes(t.TICKET_ESTADO)).length;
    const el1 = document.getElementById('sp-abiertos'); if(el1) el1.textContent = abiertos;
    const el2 = document.getElementById('sp-progreso'); if(el2) el2.textContent = progreso;
    const el3 = document.getElementById('sp-cerrados'); if(el3) el3.textContent = cerrados;
    // Render table
    const tbody = document.getElementById('saasTicketsTableBody');
    if (!tbody) return;
    if (tickets.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" style="text-align:center;padding:24px;color:var(--text-muted);">'+_t('ajs.no_hay_tickets')+'</td></tr>';
      return;
    }
    const prioridadColors = { ALTA: 'var(--danger)', MEDIA: 'var(--warning)', BAJA: 'var(--success)' };
    const estadoColors = { ABIERTO: 'var(--danger)', EN_PROCESO: 'var(--warning)', RESUELTO: 'var(--success)', CERRADO: 'var(--text-muted)' };
    tbody.innerHTML = tickets.slice(0, 50).map(t => `
      <tr>
        <td style="font-size:11px;font-weight:600;">${escHtml(t.TICKET_NUM || t.TICKET_ID)}</td>
        <td style="font-size:11px;">${escHtml(t.TICKET_ASUNTO || '')}<div style="font-size:10px;color:var(--text-muted);">${escHtml(t.EMP_NOMBRE || '')}</div></td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'}22;color:${prioridadColors[t.TICKET_PRIORIDAD] || 'var(--text-muted)'};">${escHtml(window.i18n.estado(t.TICKET_PRIORIDAD || ''))}</span></td>
        <td><span style="font-size:10px;padding:2px 8px;border-radius:10px;background:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'}22;color:${estadoColors[t.TICKET_ESTADO] || 'var(--text-muted)'};">${escHtml(window.i18n.estado(t.TICKET_ESTADO || ''))}</span></td>
        <td style="font-size:11px;">${escHtml(window.i18n.estado(t.TICKET_CATEGORIA || ''))}</td>
        <td style="font-size:10px;color:var(--text-muted);">${t.TICKET_FECHA_CREACION ? _fmtDate(t.TICKET_FECHA_CREACION) : ''}</td>
      </tr>
    `).join('');
  } catch(e) { console.warn('SaaS tickets error:', e); }
}

document.addEventListener('DOMContentLoaded', () => { setTimeout(loadSaasTickets, 500); });

/* ==========================================
   SaaS CONFIG
   ========================================== */
async function saveSaasConfig() {
  try {
    const maintenanceToggle = document.querySelector('#section-config .toggle');
    const isMaintenance = maintenanceToggle ? maintenanceToggle.classList.contains('active') : false;
    const inputs = document.querySelectorAll('#section-config input[type="number"]');
    const config = {
      maintenance_mode: isMaintenance,
      max_free_tenants: inputs[0] ? parseInt(inputs[0].value) : 3,
      rate_limit: inputs[1] ? parseInt(inputs[1].value) : 200,
    };
    const r = await fetch(API_BASE + '/api/saas/config', {
      method: 'POST', headers: HEADERS,
      body: JSON.stringify(config)
    });
    const data = await r.json();
    if (data.success) {
      if (typeof showToast === 'function') showToast(_t('ajs.configuracion_guardada'), 'success');
    }
  } catch(e) { console.warn('Save config error:', e); }
}

/* ==========================================
   INIT
   ========================================== */
window.addEventListener('load',()=>{
  loadDashboard();
  loadTenants();
});
window.addEventListener('themechange',()=>{
  if(chartRevenue){chartRevenue.update()}
  if(chartPlanes){chartPlanes.update()}
});

/* ==========================================
   CFDI DE MENSUALIDADES SaaS (w5)
   ========================================== */
function _esc(v){return window.escHtml?escHtml(v):String(v==null?'':v)}
function loadCfdiSaas(){
  apiGet('/api/saas/cfdi').then(res=>{
    const body=document.getElementById('cfdiSaasBody');const aviso=document.getElementById('cfdiSaasAviso');
    if(!body)return;
    if(!res.success){body.innerHTML='<tr><td colspan="7" style="text-align:center;color:var(--danger);padding:20px;">'+_esc(_srv(res.error, 'common.error'))+'</td></tr>';return;}
    if(aviso)aviso.innerHTML=res.configurado?'':'<div class="card" style="border-left:3px solid var(--warning);padding:10px 14px;margin-bottom:12px;font-size:12px;">'+_t('saas.falta_clave_cfdi', { clave: '<code>PLATFORM_FACTURAPI_API_KEY</code>' })+'</div>';
    const rows=res.data||[];
    if(!rows.length){body.innerHTML='<tr><td colspan="7" style="text-align:center;color:var(--text-muted);padding:20px;">'+_t('saas.sin_cobros_pagados')+'</td></tr>';return;}
    const cls={TIMBRADA:'badge-success',PENDIENTE:'badge-warning',SIN_EMITIR:'badge-warning',ERROR:'badge-danger'};
    body.innerHTML=rows.map(r=>{
      const st=r.SCF_ESTATUS||'SIN_EMITIR';const scf=parseInt(r.SCF_ID,10);const cob=parseInt(r.COB_ID,10);
      let acc='';
      if(st==='TIMBRADA')acc='<button class="btn btn-ghost btn-sm" onclick="descargarCfdiSaas('+scf+',\'pdf\')">PDF</button> <button class="btn btn-ghost btn-sm" onclick="descargarCfdiSaas('+scf+',\'xml\')">XML</button>';
      else acc='<button class="btn btn-ghost btn-sm" onclick="emitirCfdiSaas('+cob+')"><i class="fas fa-stamp" style="font-size:10px;"></i> Emitir</button>';
      const det=st==='TIMBRADA'?((r.SCF_SERIE||'')+'-'+(r.SCF_FOLIO||'')+' '+String(r.SCF_UUID||'').substring(0,8)+(r.SCF_MODO==='SANDBOX'?' (PRUEBA)':'')):(r.SCF_MOTIVO||'');
      return '<tr><td>#'+cob+'</td><td>'+_esc(r.EMP_NOMBRE||r.EMP_ID)+'</td><td>'+formatCurrency(r.COB_MONTO)+'</td><td>'+_esc(String(r.COB_FECHA_COBRO||'').substring(0,10))+'</td><td><span class="badge '+(cls[st]||'badge-gray')+'">'+_esc(st.replace('_',' ').toLowerCase())+'</span></td><td style="font-size:11px;max-width:280px;">'+_esc(det)+'</td><td>'+acc+'</td></tr>';
    }).join('');
  });
}
function emitirCfdiSaas(cobId){
  apiPost('/api/saas/cfdi/'+cobId+'/emitir',{}).then(res=>{
    showToast(_esc(res.success?_t('saas.cfdi_timbrado'):(_srv(res.error, 'saas.quedo_pendiente'))),res.success?'success':'error');loadCfdiSaas();
  });
}
function emitirCfdiSaasPendientes(){
  apiPost('/api/saas/cfdi/emitir-pendientes',{}).then(res=>{
    const d=(res&&res.data)||{};
    showToast('Timbrados: '+(d.timbrados||0)+' / pendientes: '+(d.pendientes||0)+' / errores: '+(d.errores||0),d.errores?'error':'info');loadCfdiSaas();
  });
}
function descargarCfdiSaas(scfId,fmt){
  fetch(API_BASE+'/api/saas/cfdi/'+scfId+'/'+fmt).then(r=>{if(!r.ok)throw new Error(_t('ajs.no_disponible'));return r.blob();})
    .then(b=>{const a=document.createElement('a');a.href=URL.createObjectURL(b);a.download='cfdi-mensualidad-'+scfId+'.'+fmt;document.body.appendChild(a);a.click();setTimeout(()=>{URL.revokeObjectURL(a.href);a.remove();},500);})
    .catch(e=>showToast(e.message,'error'));
}
document.addEventListener('click',function(e){
  if(e.target&&e.target.closest&&e.target.closest('.nav-item[data-section="cobros"]'))loadCfdiSaas();
});

/* ==========================================
   DATOS DE PRUEBA Y "ENTRAR COMO"
   ========================================== */
let DB_PRUEBA=[], CREDENCIALES_PRUEBA=null;
const ROLES_PRUEBA=['admin','operacion','chofer','cliente'];
function pruebaBadge(x){return x&&x.EMP_ES_PRUEBA==='S'?' <span class="badge badge-warning" data-prueba>'+escHtml(_t('saas.prueba.badge'))+'</span>':''}
function _idiomaNombre(code){try{return new Intl.DisplayNames([_loc()],{type:'language'}).of(code)||code}catch(e){return code}}
function _paisNombre(code){return window.i18n&&window.i18n.paisNombre?window.i18n.paisNombre(code):code}

function loadDatosPrueba(){
  apiGet('/api/saas/datos-prueba').then(res=>{
    DB_PRUEBA=(res&&res.success&&res.data)||[];
    renderDatosPrueba();
  });
}

function renderDatosPrueba(){
  const box=document.getElementById('pruebaLista');
  if(!box)return;
  const borrar=document.getElementById('btnBorrarDatosPrueba');
  if(borrar)borrar.disabled=!DB_PRUEBA.length;
  if(!DB_PRUEBA.length){box.innerHTML='<div style="font-size:12px;color:var(--text-muted);" data-prueba-vacio>'+escHtml(_t('saas.prueba.ninguna'))+'</div>';return;}
  box.innerHTML='<table data-prueba-tabla><thead><tr><th>'+escHtml(_t('saas.col_empresa'))+'</th><th>'+escHtml(_t('saas.prueba.col_pais'))+'</th><th>'+escHtml(_t('saas.prueba.col_idioma'))+'</th><th>'+escHtml(_t('saas.prueba.col_moneda'))+'</th><th>'+escHtml(_t('saas.prueba.accesos'))+'</th></tr></thead><tbody>'+
    DB_PRUEBA.map(e=>'<tr data-prueba-emp="'+Number(e.emp_id)+'" data-idioma="'+escHtml(e.idioma||'')+'">'+
      '<td style="font-weight:500;">#'+Number(e.emp_id)+' '+escHtml(e.nombre||'')+'</td>'+
      '<td>'+escHtml(_paisNombre(e.pais||''))+'</td>'+
      '<td lang="'+escHtml(e.idioma||'')+'">'+escHtml(_idiomaNombre(e.idioma||''))+'</td>'+
      '<td>'+escHtml(e.moneda||'')+'</td>'+
      '<td><div style="display:flex;gap:4px;flex-wrap:wrap;">'+ROLES_PRUEBA.map(rol=>{
        const u=(e.usuarios||[]).find(x=>x.rol===rol);
        if(!u)return '';
        const etiqueta=_t('saas.prueba.entrar_como_rol',{rol:_estado(rol)});
        return '<button class="btn btn-ghost btn-sm" onclick="entrarComo({usu_id:'+Number(u.usu_id)+'})" title="'+escHtml(u.usuario)+'" data-entrar-como-usu="'+Number(u.usu_id)+'" data-rol="'+rol+'"><i class="fas fa-user-secret" style="font-size:10px;"></i> '+escHtml(etiqueta)+'</button>';
      }).join('')+'</div></td></tr>').join('')+'</tbody></table>';
}

function crearDatosPrueba(){
  if(!confirm(_t('saas.prueba.confirmar_crear')))return;
  const btn=document.getElementById('btnCrearDatosPrueba');
  const antes=btn?btn.innerHTML:'';
  if(btn){btn.disabled=true;btn.innerHTML='<i class="fas fa-spinner fa-spin" style="font-size:10px;"></i> '+escHtml(_t('saas.prueba.creando'));}
  apiPost('/api/saas/datos-prueba',{}).then(res=>{
    if(btn){btn.disabled=false;btn.innerHTML=antes;}
    if(!res||!res.success){showToast(_srv(res&&res.error,'common.error'),'error');return;}
    showToast(_srv(res.message,'saas.prueba.titulo'),'success');
    mostrarCredencialesPrueba(res.data||[]);
    loadTenants();
  });
}

function borrarDatosPrueba(){
  if(!confirm(_t('saas.prueba.confirmar_borrar')))return;
  apiDelete('/api/saas/datos-prueba').then(res=>{
    if(!res||!res.success){showToast(_srv(res&&res.error,'common.error'),'error');return;}
    showToast(_srv(res.message,'saas.prueba.titulo'),'success');
    loadTenants();
  });
}

function _filasCredenciales(){
  const filas=[];
  (CREDENCIALES_PRUEBA||[]).forEach(e=>(e.usuarios||[]).forEach(u=>filas.push({e:e,u:u})));
  return filas;
}

function mostrarCredencialesPrueba(data){
  CREDENCIALES_PRUEBA=data;
  const tbody=document.getElementById('credencialesPruebaBody');
  if(tbody){
    tbody.innerHTML=_filasCredenciales().map(f=>'<tr data-cred-usu="'+Number(f.u.usu_id)+'">'+
      '<td style="font-size:12px;">'+escHtml(f.e.nombre||'')+'</td>'+
      '<td style="font-size:12px;">'+escHtml(_paisNombre(f.e.pais||''))+'</td>'+
      '<td style="font-size:12px;">'+escHtml(f.e.idioma||'')+'</td>'+
      '<td>'+escHtml(_estado(f.u.rol||''))+'</td>'+
      '<td style="font-family:monospace;font-size:12px;">'+escHtml(f.u.usuario||'')+'</td>'+
      '<td style="font-size:12px;">'+escHtml(f.u.email||'')+'</td>'+
      '<td style="font-family:monospace;font-size:12px;user-select:all;" translate="no" data-contrasena>'+escHtml(f.u.contrasena||'')+'</td>'+
      '<td><button class="btn btn-ghost btn-sm" onclick="entrarComo({usu_id:'+Number(f.u.usu_id)+'})"><i class="fas fa-user-secret" style="font-size:10px;"></i> '+escHtml(_t('saas.prueba.entrar_como'))+'</button></td></tr>').join('');
  }
  openModal('modalCredencialesPrueba');
}

function cerrarCredencialesPrueba(){
  // Las contrasenas no se quedan en la pagina al cerrar.
  CREDENCIALES_PRUEBA=null;
  const tbody=document.getElementById('credencialesPruebaBody');
  if(tbody)tbody.innerHTML='';
  closeModal('modalCredencialesPrueba');
}

function _csvCampo(v){v=String(v==null?'':v);return /[",\n;]/.test(v)?'"'+v.replace(/"/g,'""')+'"':v}
function _csvCredenciales(){
  const cab=[_t('saas.col_empresa'),_t('saas.prueba.col_pais'),_t('saas.prueba.col_idioma'),_t('saas.prueba.col_moneda'),_t('saas.col_rol'),_t('saas.col_usuario'),_t('saas.col_email'),_t('saas.prueba.col_contrasena')];
  const filas=_filasCredenciales().map(f=>[f.e.nombre,f.e.pais,f.e.idioma,f.e.moneda,f.u.rol,f.u.usuario,f.u.email,f.u.contrasena]);
  return [cab].concat(filas).map(r=>r.map(_csvCampo).join(',')).join('\r\n')+'\r\n';
}

function descargarCredencialesPrueba(){
  if(!CREDENCIALES_PRUEBA)return;
  const blob=new Blob(['\ufeff'+_csvCredenciales()],{type:'text/csv;charset=utf-8'});
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a');
  a.href=url;a.download='lastmile-datos-de-prueba.csv';
  document.body.appendChild(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

function copiarCredencialesPrueba(){
  if(!CREDENCIALES_PRUEBA)return;
  const txt=_csvCredenciales();
  const ok=()=>showToast(_t('saas.prueba.copiado'),'success');
  if(navigator.clipboard&&navigator.clipboard.writeText)navigator.clipboard.writeText(txt).then(ok).catch(()=>{});
}

// "Entrar como": abre la sesion de soporte en otra pestana (el panel SaaS sigue abierto en esta).
function entrarComo(q){
  let w=null;
  try{w=window.open('/soporte.html','_blank');}catch(e){w=null;}
  apiPost('/api/saas/entrar-como',q).then(res=>{
    if(!res||!res.success||!res.token){
      if(w&&!w.closed)w.close();
      showToast(_srv(res&&res.error,'common.error'),'error');
      return;
    }
    const datos={token:res.token,expires_in:res.expires_in,panel:res.panel,idioma:res.idioma,soporte:res.soporte,data:res.data};
    const url='/soporte.html#s='+encodeURIComponent(JSON.stringify(datos));
    if(w&&!w.closed){w.location.replace(url);return;}
    showToast(_t('saas.prueba.popup_bloqueado'),'info');
    window.location.href=url;
  });
}


/* ==========================================
   PRECIOS POR MONEDA (lo que se cobra fuera de Mexico)
   ========================================== */
let PRECIOS_MONEDA=[];
function loadPreciosMoneda(){
  apiGet('/api/saas/precios-moneda').then(res=>{
    PRECIOS_MONEDA=(res&&res.success&&res.data)||[];
    renderPreciosMoneda();
  });
}
function _fmtMonedaPlan(v,moneda){
  try{return new Intl.NumberFormat(_loc(),{style:'currency',currency:moneda}).format(v);}catch(e){return moneda+' '+v;}
}
function renderPreciosMoneda(){
  const box=document.getElementById('preciosMonedaTabla');
  if(!box)return;
  const planes=['STARTER','PRO','ENTERPRISE'];
  box.innerHTML='<table data-precios-moneda><thead><tr><th>'+escHtml(_t('saas.col_moneda'))+'</th>'+planes.map(p=>'<th>'+escHtml(p.charAt(0)+p.slice(1).toLowerCase())+'</th>').join('')+'</tr></thead><tbody>'+
    PRECIOS_MONEDA.map(f=>'<tr data-moneda="'+escHtml(f.moneda)+'"><td style="font-weight:600;">'+escHtml(f.moneda)+'</td>'+planes.map(pl=>{
      const c=(f.planes||{})[pl]||{};
      if(f.moneda==='MXN')return '<td>'+escHtml(_fmtMonedaPlan(c.precio,'MXN'))+'</td>';
      const est=c.confirmado?'<span class="badge badge-success" data-confirmado>'+escHtml(_t('saas.precio_confirmado'))+'</span>':'<span class="badge badge-warning" data-sin-confirmar>'+escHtml(_t('saas.precio_sin_confirmar'))+'</span>';
      return '<td><input type="number" class="input" min="0.01" step="0.01" style="width:110px;" data-pm-moneda="'+escHtml(f.moneda)+'" data-pm-plan="'+pl+'" value="'+(c.precio==null?'':Number(c.precio))+'"> '+est+'</td>';
    }).join('')+'</tr>').join('')+'</tbody></table>';
}
function guardarPreciosMoneda(){
  const filas=[...document.querySelectorAll('[data-pm-moneda]')].map(i=>({moneda:i.dataset.pmMoneda,plan:i.dataset.pmPlan,precio:i.value,confirmado:true})).filter(f=>f.precio!=='');
  apiPut('/api/saas/precios-moneda',{precios:filas}).then(res=>{
    if(res&&res.success){PRECIOS_MONEDA=res.data||[];renderPreciosMoneda();showToast(_t('saas.precios_guardados'),'success');}
    else showToast(_srv(res&&res.error,'common.error'),'error');
  });
}
