'use strict';
// Mỗi dòng mô tả dữ liệu tại ranh giới của một bước. Bước sau dùng lại đầu ra này.
function relayBook(which, seq) {
  const c=getCase(which), {profile:p,uid,persona,name,n,view,table,sql,compiled,rows,params,q,sub,moving}=c;
  const key='101:'+uid, suffix='101-'+uid, v='ai_mcp.'+view, virtual=sql.split('FROM ')[1].split(' ')[0];
  const grade=which==='score', notes=which==='weekly', missing=which==='missing';
  const query=q+' '+sub, compact=JSON.stringify, id='rpc_1_demo', principal=p.user;
  const grant=p.rights.find(g=>moving?g[1]==='MOVING':notes?g[0]==='nhanxet_tuan':g[4]===202);
  const grantInfo=grant[0]+' · '+grant[1]+' · '+(moving?'nhóm G1 · môn 106':'lớp '+grant[2]+(grade?' · môn 202':''));
  const keys=compact({sub:p.sub,year:2026,keys:[key]});
  const claims=compact({sub:p.sub,school_year_id:2026,memberships:[{school_id:101,account_id:uid}]});
  const auth='Authorization: Bearer [JWT đã ẩn]\nx-strict-tenant: 101';
  const sqlread='v_auth_permission(p_subject={sub:String}, p_year_id={year:UInt32}, p_keys={keys:Array(String)})';
  const rights=n+' quyền · '+key+' · năm 2026',fp='scope_fingerprint = '+p.fp;
  const select='FROM '+v+'\n'+compact(params), check=notes?'nhanxet_tuan':moving?'diem_mon_th':'diem_mon_thcs_thpt';
  const condition=grade?'school_id = 101 · classroom_id = 10102\nis_moving_class = 0 · subject_id = 202':notes?'school_id = 101 · domain = nhanxet_tuan\nclassroom_id = 10101':missing?'is_moving_class = 1\nmoving_group_id không có trong bảng':'is_moving_class = 1 · subject_id = 106\nmoving_group_id = G1';
  const count=grade?12:notes?36:missing?0:24;
  const summary=rows.length>1?compact(rows[0])+'\n… và '+(rows.length-1)+' hàng khác':compact(rows);
  const text=seq[21].verdict, book=[];
  const add=(send,format,value,read,out)=>book.push({send,format,value,read,out});
  add('Khi bạn bấm Gửi, trình duyệt chuyển câu hỏi cho Chat Host, phần tiếp nhận tin nhắn trên máy chủ. JSON là cách ghi từng mục theo cặp tên và giá trị.',
      'JSON trích từ yêu cầu',compact({persona,message:query}),
      'Chat Host đọc persona để tìm hồ sơ của '+name+'. Từ hồ sơ, máy chủ lấy tài khoản '+uid+' thuộc trường 101. Câu hỏi được giữ lại trong message. Việc người hỏi nhắc tới một lớp chưa cấp quyền xem lớp đó.',
      'Máy chủ đã tìm được hồ sơ mẫu. Bước tiếp theo là xác nhận trường đang được hỏi.');
  add('Từ hồ sơ ở bước 01, máy chủ tạo giấy xác nhận điện tử gọi là JWT. Máy chủ ký để phần xác thực phát hiện nếu ai đó sửa thông tin. Hai phần cùng chạy trong một chương trình nên chuyển thẳng cho nhau hai giá trị dưới đây.',
      'Giấy xác nhận và trường muốn hỏi',auth,
      'Sau chữ Bearer là JWT đã được che. Máy chủ kiểm tra chữ ký, nơi cấp, nơi nhận và hạn dùng. Giấy ghi tài khoản '+uid+' ở trường 101. Dòng x-strict-tenant cho biết lần này muốn hỏi trường 101. Hai mã trường khớp nên máy chủ giữ đúng cặp này.',
      key+' nghĩa là tài khoản '+uid+' tại trường 101. Đã biết cần tra quyền của ai. Chưa biết người đó được xem gì.');
  add('Máy chủ dùng tài khoản đọc quyền mcp_auth_reader để hỏi ClickHouse, nơi lưu dữ liệu của trường. Nó gọi một câu tìm kiếm đã lưu sẵn, gọi là view v_auth_permission.',
      'Tham số gắn vào SELECT',keys,
      'ClickHouse tra bảng phân công bằng cả ba thông tin. sub là định danh của người hỏi, year là năm học, keys chứa cặp trường và tài khoản. Chỉ tìm theo số '+uid+' có thể nhầm với người mang cùng số ở một trường khác.',
      'View có đủ ba điều kiện để tra bảng ai_core.permission.');
  add('ClickHouse mở định nghĩa view và áp dụng các điều kiện sau khi đọc bảng quyền. Mũi tên này là thao tác SQL bên trong máy chủ.',
      'Điều kiện đã thay giá trị để dễ đọc',"is_active = 1\nAND sso_subject = '"+p.sub+"'\nAND school_year_id = 2026\nAND concat(toString(school_id), ':', toString(user_id)) IN ['"+key+"']",
      'Chính sách mcp_permissions kiểm tra trạng thái đang bật. Ở nhánh mcp_auth_reader, chính v_auth_permission kiểm tra danh tính, năm và cặp tài khoản. Chỉ so mã trường sẽ lấy lẫn quyền của người khác.',
      'Bộ lọc giữ các quyền của '+name+' trong năm đang hỏi.');
  add('Bảng quyền cung cấp các dòng khớp cho view. Đây là một dòng trong số '+n+' quyền, rút gọn để đối chiếu ở bước lọc dữ liệu.',
      'Dòng quyền sẽ dùng lại ở bước 17',grantInfo,
      'View loại các dòng giống hệt nhau. '+(grade?'Môn 202 và lớp 10102 nằm trên cùng một dòng. Quyền môn 201 của lớp 10101 không được ghép sang 10102.':notes?'Dòng nhận xét gắn với lớp 10101. Việc có quyền dạy ở 10102 không tạo ra dòng nhận xét cho lớp đó.':'G1 viết tắt mã nhóm Moving. Mã nhóm, môn 106 và cấp MOVING phải đi cùng nhau.')+' Máy chủ nhận cả những quyền khác của người này.',
      'View trả về '+n+' dòng quyền, chưa trả dữ liệu học sinh.');
  add('ClickHouse trả kết quả của câu SELECT vừa rồi. Trình điều khiển giải mã các cột và dòng cho hàm xác thực.',
      'Ví dụ một dòng sau giải mã',compact({school_id:101,user_id:uid,domain:grant[0],grant_level:grant[1],classroom_id:grant[2],moving_group_id:grant[3],subject_id:grant[4]}),
      'Máy chủ kiểm tra lại cặp '+key+' rồi ghi từng phân công thành một mục gọi là ScopeGrant. Có '+n+' quyền hợp lệ nên tiếp tục. Nếu cần, hàm lấy thêm tóm tắt cơ cấu trường, sau đó tạo phạm vi bất biến và dấu vân tay từ danh tính cùng các quyền.',
      'Xác nhận lần 1 thành công. Host nhận phạm vi sử dụng cho lượt chat.');
  add('Phần xác thực giao danh sách quyền đã kiểm tra cho phần chat. Máy chủ giữ danh sách cố định cho lần xử lý này và tạo một mã nhận diện bộ quyền.',
      'Phạm vi trả cho Host',rights+'\n'+fp,
      'Host dùng phạm vi để chuẩn bị ngữ cảnh và kiểm tra kết quả đã lưu. Mã này (scope_fingerprint) giúp tách kết quả của các bộ quyền khác nhau. Với ví dụ này chưa có câu trả lời lưu sẵn, nên Host chuyển câu hỏi cho mô hình.',
      'Host chuẩn bị mô tả công cụ, bảng ảo và câu hỏi của '+name+'.');
  add('Trong nhánh chat minh họa, Chat Host gửi câu hỏi và cách gọi công cụ tới dịch vụ AI qua HTTPS.',
      'Trích thông điệp gửi mô hình',compact({role:'user',content:query}),
      'Mô hình dùng mô tả dữ liệu để chọn bảng ảo '+virtual+'. '+(moving?'Đề bài đã ghi môn 106 và cả hai học kỳ.':notes?'Hai lớp được quy đổi thành 10101 và 10102.':'10A2 được quy đổi thành 10102 và học kỳ 1 thành term_id = 1.')+' Ví dụ giả định đã biết mã. Nếu cần tra danh mục, mỗi lần gọi thêm vẫn qua MCP.',
      'AI đề xuất dùng công cụ query_data và viết cách tìm dữ liệu thành câu lệnh SQL.');
  add('Dịch vụ AI trả đề xuất cho Host. Giá trị sql dưới đây là câu đã dùng để kiểm chứng, đặt trong lời gọi công cụ minh họa.',
      'Nội dung arguments.sql',sql,
      'Host đọc tên công cụ và giá trị sql, giữ nguyên câu lệnh ở params.arguments.sql. Host tạo mã '+id+' cho yêu cầu và lấy JWT từ phiên để gắn vào header.',
      'Máy chủ gửi đề nghị đến MCP, phần kiểm soát việc gọi công cụ.');
  add('Máy chủ chuyển lời gọi đến MCP ngay trong cùng chương trình bằng ASGI. Hai dòng đầu đi kèm yêu cầu để xác minh danh tính. Phần JSON bên dưới ghi tên công cụ, câu lệnh và số hiệu của lượt gọi.',
      'Header và thân JSON-RPC rút gọn',auth+'\n'+compact({id,method:'tools/call',params:{name:'query_data',arguments:{sql}}}),
      'MCP đọc method, tên công cụ và các đối số. Nó giữ id để trả đúng lời gọi, lấy hai header để xác minh. Ở thời điểm này ClickHouse chưa nhận câu SQL nghiệp vụ.',
      'MCP yêu cầu xác nhận lại JWT và trường 101 trước khi dùng SQL.');
  add('MCP chuyển chính hai giá trị trong header cho hàm xác thực. Hàm tự xác minh và giải mã JWT lần thứ hai.',
      'Các trường đọc trong JWT đã xác minh',claims,
      'Hàm đối chiếu x-strict-tenant với memberships để lập lại khóa '+key+'. Nếu token cũ có trường access thì hàm bỏ trường đó. Nó không dùng danh sách quyền mô hình đề xuất.',
      'Đọc lại bảng quyền cho từng lần gọi công cụ.');
  add('Hàm dùng lại tài khoản dịch vụ mcp_auth_reader để gửi SELECT sang ClickHouse. Lần gọi này diễn ra sau khi Host nhận đề xuất của AI.',
      'View và bộ tham số lần 2',sqlread+'\n'+keys,
      'View áp dụng lại phép lọc ở bước 04. Nếu quản trị viên vừa tắt quyền và thay đổi đã có hiệu lực thì dòng đó không còn trong lần đọc này, dù JWT giống ban đầu.',
      'ClickHouse trả tập quyền tại thời điểm MCP gọi công cụ.');
  add('ClickHouse trả các dòng quyền về hàm xác thực. Hàm kiểm tra, dựng lại phạm vi và tính dấu vân tay mới từ dữ liệu vừa nhận.',
      'Sau khi xử lý câu trả lời của DB',rights+'\n'+fp,
      'Ở ví dụ này quyền chưa đổi, hai lần đọc cho cùng dấu vân tay. Nếu số quyền hợp lệ bằng 0, máy chủ trả 403. Còn quyền khác nhưng thiếu đúng quyền cần hỏi thì truy vấn có thể vẫn chạy và trả tập rỗng.',
      'Xác nhận lần 2 thành công. MCP có phạm vi riêng cho công cụ.');
  add('Hàm trả phạm vi vừa tạo cho MCP. MCP gắn phạm vi đó vào lần gọi rồi lấy lại SQL đã giữ ở bước 10.',
      'Phần FROM trước và sau khi kiểm tra','FROM '+virtual+'\n↓\n'+select,
      'MCP tách câu lệnh thành từng phần để kiểm tra bảng và cột. Nó đổi tên bảng AI dùng thành tên view được phép đọc, rồi gắn điều kiện trường, năm và kỳ phù hợp. Khóa bộ nhớ đệm phụ thuộc SQL, tham số và dấu vân tay. Ví dụ đi theo nhánh chưa có kết quả lưu.',
      'MCP có câu SQL đã kiểm tra và chọn tài khoản theo phạm vi.');
  add('MCP dùng tài khoản sau để gửi SELECT đã biên dịch tới ClickHouse qua 127.0.0.1:8123. Trình điều khiển xử lý thông tin đăng nhập.',
      'Tên tài khoản và view đích',principal+'\nFROM '+v,
      'ClickHouse kiểm tra quyền SELECT trên view. Tên tài khoản gồm mã băm của sub, năm và cặp '+suffix+'. Dấu gạch ngang là quy ước của tên tài khoản DB. Khóa '+key+' dùng dấu hai chấm chỉ phục vụ bước tra quyền trước đó.',
      'ClickHouse mở view và nhận biết tài khoản kết nối qua currentUser().');
  add('View cần đọc ai_core.permission. ClickHouse áp dụng chính sách của tài khoản định nghĩa view mcp_rls và sử dụng người kết nối trong currentUser().',
      'Dữ liệu chính sách dùng để đối chiếu','currentUser() = '+principal+'\nCặp cần khớp = '+suffix,
      'Chính sách kiểm tra tiền tố chứa mã băm và năm rồi tìm '+suffix+' trong các phần của tên đăng nhập. Dòng tắt hoặc sai cặp bị loại. View chọn các quyền phù hợp nghiệp vụ, trong đó có '+check+'.',
      'Quyền cần kiểm tra tiếp là '+grantInfo+'.');
  add('ClickHouse so các thuộc tính trên cùng dòng quyền với dữ liệu trong ai_core.'+table+'. Đây là phép đối chiếu tại DB, không phát sinh gói HTTP.',
      missing?'Hai trường cần phân biệt':'Điều kiện quyết định trong ví dụ',condition,
      grade?'Mỗi môn của 10A2 có 12 dòng. Môn 202 khớp, năm môn còn lại bị loại. Chính sách mcp_scores lọc trên bảng gốc và view tiếp tục giới hạn các dòng.':notes?'View tìm đúng quyền nhận xét tuần cho lớp 10101. Trong 72 nhận xét, 36 dòng của 10101 khớp, 36 dòng của 10102 bị loại.':missing?'Cờ 1 chỉ cho biết loại lớp. Tám bản ghi thiếu mã nhóm để so với G1. View không dùng quyền MOVING để mở các bản ghi đó, dù bước 13 đã xác nhận quyền.':'Mỗi dòng điểm còn mã nhóm để so với G1. Với môn 106, 24 dòng khớp. Nếu có dòng cùng môn thuộc G2 thì quyền G1 không cho phép lấy dòng đó.',
      'Còn '+count+' dòng để thực hiện phép đếm.');
  add('Sau khi lọc, ClickHouse chạy phần tổng hợp của SELECT trên '+count+' dòng còn lại.',
      'Kết quả sau phép đếm',summary,
      missing?'count() không có GROUP BY trả một hàng duy nhất. n = 0 nghĩa là không đếm được bản ghi tổng hợp hợp lệ. row_count = 1 vì phản hồi vẫn chứa hàng mang giá trị 0.':moving?'GROUP BY lớp và kỳ tạo tám tổ hợp. Mỗi tổ hợp có n = 3, nên tổng số dòng điểm là 24. Cột n không phải số học sinh duy nhất.':'GROUP BY '+(grade?'subject_name':'classroom_name')+' tạo một nhóm duy nhất. n = '+count+' là số bản ghi trong nhóm, còn số hàng trong phản hồi là 1.',
      'ClickHouse trả '+rows.length+' hàng kết quả cho trình điều khiển.');
  add('ClickHouse gửi phản hồi của SELECT trên kết nối HTTP. Sau khi giải mã, trình điều khiển cung cấp tên cột và dữ liệu cho MCP.',
      'Kết quả Python rút gọn',compact({columns:Object.keys(rows[0]),row_count:rows.length})+'\n'+summary,
      'MCP kiểm tra dữ liệu đầu ra, tách bảng cho giao diện và bản xem trước cho mô hình. Bảng có tối đa 200 dòng, bản xem trước tối đa 50. Ví dụ có '+rows.length+' hàng nên không chạm giới hạn.',
      'MCP đóng gói hai phần vào một phản hồi JSON-RPC.');
  add('MCP trả JSON-RPC cho Chat Host qua ASGI. id được giữ nguyên từ yêu cầu bước 10.',
      'Các trường Host sẽ đọc',compact({id,result:{structuredContent:{row_count:rows.length},isError:false}}),
      'Host kiểm tra trạng thái HTTP và trường error. Khi thành công, nó giữ result.structuredContent để dựng bảng, dùng nội dung result.content cho vòng chat. Dữ liệu gỡ lỗi và thông tin kiểm toán nằm ở phần riêng.',
      'Host giữ bảng cho trình duyệt và gửi kết quả công cụ cho AI.');
  add('Host đưa phần xem trước của công cụ vào lượt chat tiếp theo. Dưới đây là ví dụ rút gọn phần dữ liệu mô hình nhận.',
      'Nội dung kết quả công cụ',summary,
      'AI dùng các giá trị đã lọc để viết lời giải thích. '+(missing?'Giá trị 0 chỉ mô tả các dòng xem được. AI không thể từ đó suy ra rằng nhóm không có điểm.':'AI chỉ biết kết quả trong phạm vi đã cấp.')+' Nếu mô hình gọi thêm công cụ, luồng quay lại bước 10.',
      'Trong ví dụ này mô hình đã có thể trả lời.');
  add('Mô hình trả văn bản minh họa cho Host. Hãy so số trong câu với giá trị n ở bước 18.',
      'Câu trả lời minh họa',text,
      'Host ghép lời giải thích với bảng đã giữ từ phản hồi MCP. Bảng hiển thị lấy từ dữ liệu công cụ, nên không cần phân tích ngược văn bản trả lời thành các con số.',
      'Host đẩy bảng và văn bản về kết nối HTTP mở ở bước 01.');
  add('Máy chủ gửi kết quả từng phần qua kết nối đã mở từ bước 01. Cách truyền này gọi là SSE. Đây là một sự kiện chứa phần văn bản của câu trả lời.',
      'Trích luồng sự kiện','event: answer_delta\ndata: '+compact({delta:text})+'\n\n',
      'Trình duyệt dựng bảng từ table_ready, nối từng delta để hiển thị câu trả lời và khép lượt khi gặp done. '+(missing?'Muốn kiểm tra nguyên nhân số 0, hãy xem cách tính lại từ điểm chi tiết bên dưới.':'Bạn có thể quay lại bước 17 để xem vì sao chỉ các dòng này được tính.'),
      'Kết thúc lượt chat của '+name+'. '+c.result+'.');
  return book;
}

