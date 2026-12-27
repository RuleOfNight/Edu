'use strict';
let k='score',i=0,seq=steps(k),guide=relayBook(k,seq);
const num=n=>String(n).padStart(2,'0');
function showMain(){
 const s=seq[i],c=getCase(k),a=guide[i],n=seq[i+1];
 $('question').textContent=c.q;
 $('diagram').innerHTML='<div class="bar"><strong>'+labels[s.a]+' → '+labels[s.b]+'</strong>'+chip(s.channel)+'</div><div class="map">'+networkMap(s,k)+'</div><div class="legend"><span><i class="dot"></i>Gửi</span><span><i class="dot blue"></i>Nhận</span><span class="small">Chọn khối để xem vai trò</span></div><div id="role"></div>';
 $('info').innerHTML='<div class="eyebrow">'+phases[s.ph]+' · '+num(i+1)+' / 23</div><h2>'+s.title+'</h2><p>'+a.send+'</p><div class="excerpt"><span class="cap">'+a.format+'</span>'+pre(a.value)+'</div>'+(i===1?'<div class="identity"><span>Trường <b>101</b></span><span>+</span><span>Tài khoản <b>'+c.uid+'</b></span><span>→</span><b>101:'+c.uid+'</b></div>':'')+'<h3>'+labels[s.b]+' làm gì?</h3><p>'+a.read+'</p><div class="box ok"><b>'+a.out+'</b></div>';
 $('count').textContent=n?num(i+1)+'/23 · Tiếp theo · '+labels[n.a]+' → '+labels[n.b]:'23/23 · Đã trả lời người hỏi';
 $('progress').value=i+1;$('jump').value=i;$('prev').disabled=i===0;
 $('next').textContent=n?'Tiếp →':'Từ đầu ↺';
 $('inside').innerHTML=explainNow(c,s);
}
function move(j){i=Math.max(0,Math.min(seq.length-1,j));showMain();window.scrollTo(0,0)}
$('case').innerHTML=Object.entries(cases).map(([key,[name]])=>'<option value="'+key+'">'+name+'</option>').join('');
function resetLab(){k=$('case').value;seq=steps(k);guide=relayBook(k,seq);$('jump').innerHTML=seq.map((s,j)=>'<option value="'+j+'">'+num(j+1)+' · '+s.title+'</option>').join('');move(0)}
$('case').onchange=resetLab;$('jump').onchange=e=>move(+e.target.value);
$('next').onclick=()=>move((i+1)%seq.length);$('prev').onclick=()=>move(i-1);
function explainNow(c,s){
 const title=['Hồ sơ có sẵn trên máy chủ','Đọc giấy xác nhận','Ba thông tin dùng để tìm quyền','Bảng phân công','Những dòng khớp','Lần kiểm tra thứ nhất','Chuẩn bị công cụ','Yêu cầu AI minh họa','SQL là lời yêu cầu tìm dữ liệu','Máy chủ gắn danh tính','So lại trường và tài khoản','Lần đọc quyền thứ hai','Nếu phân công vừa thay đổi','Câu lệnh trước và sau kiểm tra','Tài khoản truy vấn','Quyền trên từng dòng','Xem cụ thể dòng nào được giữ','Kết quả đã tính','Bảng cho người và bản xem trước cho AI','Trả đúng lời gọi','AI nhận phần dữ liệu đã lọc','Ghép lời giải thích với bảng','Bảng trở về trình duyệt'][i];
 const body=inlineExample(c);
 const files=[...new Set([s.code,...({1:['verify'],9:['asgi'],13:['cache'],16:['policy'],22:['stream']}[i]||[])].filter(x=>source[x]))];
 return '<section class="panel pad"><h3>'+title+'</h3>'+body+(s.fail?'<div class="call">'+s.fail+'</div>':'')+'</section><section class="panel pad"><h3>Dữ liệu ở bước '+num(i+1)+'</h3><p class="small">'+s.channel+' · Ví dụ đã che thông tin đăng nhập</p>'+pre(s.payload)+files.map(f=>'<details><summary>Mã nguồn · '+source[f][0]+' · '+source[f][1]+'–'+source[f][2]+'</summary>'+pre(source[f][3])+'</details>').join('')+'</section>';
}
function inlineExample(c){
 const uid=c.uid,n=c.n,pair='101:'+uid;
 if(i===0)return fieldsB([['Tên đăng nhập mẫu',c.persona],['Cơ sở Cầu Giấy','101'],['Tài khoản tại cơ sở',uid],['Năm tra quyền',2026]])+'<p>Bạn chọn vai trong demo. Hệ thống thật cần dùng phiên đăng nhập đã xác thực.</p><p>Ở đây trình duyệt gọi máy chủ trên cùng máy tính. Cổng 8000 nhận câu hỏi. Cổng 8123 nhận yêu cầu tra cứu ở ClickHouse. Docker chuyển kết nối từ máy đến nơi chạy ClickHouse. PostgreSQL nằm ngoài luồng này.</p><h3>VPC minh họa · Mạng riêng trên đám mây</h3><p>Nếu triển khai theo sơ đồ bên dưới, người dùng chỉ vào cổng web. Ứng dụng nằm ở mạng riêng và chỉ ứng dụng được kết nối tới mạng chứa dữ liệu. Đây là đề xuất.</p><div class="network">'+topology(1)+'</div>';
 if(i===1)return '<p>JWT giống một giấy xác nhận điện tử. Máy chủ ký để phát hiện thông tin bị sửa. Chữ ký không che nội dung. Người cầm chuỗi còn hạn có thể sử dụng nó, nên phải giữ kín.</p>'+fieldsB([['Bearer','Đọc chuỗi nằm sau khoảng trắng'],['sub · Định danh',c.profile.sub],['memberships · Tài khoản theo trường','Trường 101, tài khoản '+uid],['x-strict-tenant · Trường muốn hỏi','101']])+messageB(pair,'Dấu hai chấm ghép số trường với mã tài khoản trên cùng hồ sơ. Chưa có thông tin về môn được xem.');

 const pic={4:7,10:4,12:9,16:11,17:12,22:13}[i];
 if(k==='score' && pic!==undefined){lesson=pic;return ((i===10||i===12)?'<p class="small">Thử tình huống khác ngay tại bước này. Khi bấm Tiếp, ví dụ chính vẫn dùng hồ sơ đúng và đủ 7 quyền.</p>':'')+'<div id="picB" class="pictureB">'+sketchB()+'</div>'}
 if(i===4)return tbl(['Nghiệp vụ','Phạm vi','Lớp / nhóm','Môn'],c.profile.rights.map(([d,l,id,g,m])=>[d,l,id||g,m||'—']));
 if(i===16)return filterTable(k)+(c.moving?'<div class="box gold"><b>Hai cách xử lý báo cáo Moving</b><p>A · Đã thử. Lọc điểm theo mã nhóm G1 trước rồi đếm. Có 24 dòng, chia thành 8 nhóm theo lớp và kỳ.</p><p>B · Đề xuất. Giữ mã nhóm khi gộp, lọc lại theo G1 rồi cộng số dòng. Cờ học theo nhóm không đủ để xác định G1.</p></div>':'');
 if(i===17||i===22)return tbl(Object.keys(c.rows[0]),c.rows.map(r=>Object.values(r)));
 return '<ol class="process">'+seq[i].work.map(x=>'<li>'+x+'</li>').join('')+'</ol>';
}
function filterTable(k){if(k==='score')return tbl(['Môn ở 10A2','Số dòng','Đối chiếu với 202'],['Toán Song ngữ','Vật lý','Ngữ văn','Tiếng Anh IELTS','Tin học','Thể chất'].map((x,i)=>Object.assign([202+i+' · '+x,12,i?'Loại':'Giữ'],{good:!i})));if(k==='weekly')return tbl(['Lớp','Quyền nhận xét','Kết quả'],[['10A1','10101','Giữ 36'],['10A2','Không có','Loại 36']]);return tbl(['Lớp','HK1','HK2','Có mã nhóm?'],[10121,10122,10151,10152].map(x=>[x,...(k==='missing'?[1,1,'Thiếu']:[3,3,'G1'])]))}
const roles={web:'Chọn vai trò demo, nhập câu hỏi, nhận bảng và câu trả lời. Trình duyệt không có mật khẩu ClickHouse.',host:'Tạo JWT, xác nhận trước khi chat, gọi mô hình, gắn header khi gọi MCP và trả dần câu trả lời.',auth:'Phần xác minh được dùng cả khi nhận câu hỏi và khi chạy công cụ. Xác minh JWT, giới hạn cơ sở, tra quyền và xây dựng phạm vi bất biến cho mỗi yêu cầu.',mcp:'Kiểm tra lại danh tính cho từng lần gọi, lọc cột, bảng và cấu trúc SQL. Thực thi truy vấn với tài khoản theo phạm vi.',ai:'Đề xuất lời gọi công cụ và diễn giải kết quả. Chỉ xuất hiện khi dùng nhánh chat có mô hình.',reader:'v_auth_permission được mcp_auth_reader gọi theo danh tính, năm và cặp trường:tài khoản. Tài khoản đọc quyền không có quyền đọc điểm.',perm:'ai_core.permission lưu quyền. Chính sách mcp_permissions dùng danh tính kết nối và is_active khi view đọc các quyền.',view:'View nghiệp vụ có quyền đọc dữ liệu cần thiết qua tài khoản định nghĩa mcp_rls. Người dùng chỉ được gọi view đã cấp.',rows:'Bảng gốc chứa điểm, nhận xét hoặc số liệu tổng hợp. Bước 17 cho thấy điều kiện nào giới hạn dữ liệu.'};
function describeNode(e){const el=e.target.closest('[data-node]');if(!el)return;const id=el.dataset.node;$('role').innerHTML='<b>'+labels[id]+'</b> · '+roles[id]}
document.addEventListener('click',describeNode);
document.addEventListener('keydown',e=>{if($('legacy-lab')?.hidden)return;if(e.target.closest('[data-node]')&&['Enter',' '].includes(e.key)){e.preventDefault();describeNode(e);return}if(e.target.matches('input,select,textarea')||e.ctrlKey||e.altKey||e.metaKey)return;if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();move(i+(e.key==='ArrowLeft'?-1:1))}});
resetLab();
