package org.smallitem.operator;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Typeface;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.text.InputType;
import android.view.View;
import android.view.WindowManager;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.net.*;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.*;

public final class MainActivity extends Activity {
    private enum Transport {
        ETHERNET("Ethernet", "http://10.77.0.2:8765"), USB("USB", "http://127.0.0.1:8765");
        final String label, base;
        Transport(String label, String base){this.label=label;this.base=base;}
    }
    private Transport transport = Transport.USB;
    private int connectedGeneration = -1;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newSingleThreadExecutor();
    private final Map<String, Bitmap> cache = new LinkedHashMap<>();
    private LinearLayout root, main, rows;
    private TextView status, profileStatus, controlState, commandResult;
    private final TextView[] tabs = new TextView[5];
    private static final int OVERRIDE_TAB=4;
    private LinearLayout overrideGrid;
    private TextView overrideStatus, overrideFeedback;
    private Button overrideMode;
    private JSONArray overrideClasses;
    private String overrideMapKey="", overrideFrameId="", overrideGridKey="", submittedId="", overrideMessage="";
    private boolean overrideWrite;
    private int activeTab;
    private boolean gridHistory;
    private TextView logPageText, serialTitle;
    private static final String LOGO = "// // //      _____    ____     ____     ____    _   __    __ __    __      ______        _____    ______    ____     ___      ____     ___    ______    ____     ____          ____    _   __    ___    ______    ____     ____   // // //" + "\n" +
        "// // //     / ___/   / __ \\   / __ \\   /  _/   / | / /   / //_/   / /     / ____/ ___   / ___/   / ____/   / __ \\   /   |    / __ \\   /   |  /_  __/   / __ \\   / __ \\ ___    /  _/   / | / /   /   |  /_  __/   / __ \\   / __ \\  // // //" + "\n" +
        "// // //     \\__ \\   / /_/ /  / /_/ /   / /    /  |/ /   / ,<     / /     / __/   /__/   \\__ \\   / __/     / /_/ /  / /| |   / /_/ /  / /| |   / /     / / / /  / /_/ //__/    / /    /  |/ /   / /| |   / /     / / / /  / /_/ /  // // //" + "\n" +
        "// // //    ___/ /  / ____/  / _, _/  _/ /    / /|  /   / /| |   / /___  / /___         ___/ /  / /___    / ____/  / ___ |  / _, _/  / ___ |  / /     / /_/ /  / _, _/       _/ /    / /|  /   / ___ |  / /     / /_/ /  / _, _/   // // //" + "\n" +
        "// // //   /____/  /_/      /_/ |_|  /___/   /_/ |_/   /_/ |_|  /_____/ /_____/        /____/  /_____/   /_/      /_/  |_| /_/ |_|  /_/  |_| /_/      \\____/  /_/ |_|       /___/   /_/ |_/   /_/  |_| /_/      \\____/  /_/ |_|    // // //";
    private ImageView live;
    private TextView serialText;
    private TextView logCount;
    private ScrollView serialScroll;
    private int serialLines = 1;
    private JSONObject serialSnapshot = new JSONObject();
    private ScrollView historyScroll;
    private EditText editor;
    private volatile String token = "";
    private volatile boolean running, showcase = true;
    private volatile int generation;
    private boolean busy;
    private long leaseAt;
    private JSONObject state = new JSONObject();
    private String rowKey = "";
    private final Runnable tick = new Runnable() {
        public void run() {
            if (!running) return;
            if (!busy && !overrideWrite && (transport==Transport.USB || !token.isEmpty())) poll();
            ui.postDelayed(this, 500);
        }
    };

    @Override public void onCreate(Bundle b) {
        super.onCreate(b);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        getWindow().getDecorView().setSystemUiVisibility(5894);
        root = vertical();
        root.setPadding(dp(8), dp(4), dp(8), dp(4));
        root.setBackgroundColor(0xff101820);
        setContentView(root);
        LinearLayout header = horizontal();
        header.setGravity(android.view.Gravity.TOP);
        root.addView(header, new LinearLayout.LayoutParams(-1, -2));
        LinearLayout identity = vertical();
        header.addView(identity, new LinearLayout.LayoutParams(0,-2,1));
        TextView logo = text("", 7);
        android.text.SpannableString logoArt=new android.text.SpannableString(LOGO);
        int offset=0;
        for(String line:LOGO.split("\\n")){
            int stripeWidth=8;
            logoArt.setSpan(new android.text.style.ForegroundColorSpan(0xff69c7d9),offset,offset+stripeWidth,0);
            logoArt.setSpan(new android.text.style.ForegroundColorSpan(0xff69c7d9),offset+line.length()-stripeWidth,offset+line.length(),0);
            offset+=line.length()+1;
        }
        logo.setText(logoArt);
        logo.setLetterSpacing(0);
        logo.setBreakStrategy(android.text.Layout.BREAK_STRATEGY_SIMPLE);
        logo.setHyphenationFrequency(android.text.Layout.HYPHENATION_FREQUENCY_NONE);
        logo.setTypeface(Typeface.MONOSPACE);
        logo.setPadding(0,0,0,0);
        logo.setIncludeFontPadding(false);
        logo.setMaxLines(5);
        logo.setHorizontallyScrolling(false);
        logo.setAutoSizeTextTypeUniformWithConfiguration(2,12,1,android.util.TypedValue.COMPLEX_UNIT_SP);
        identity.addView(logo,new LinearLayout.LayoutParams(-1,dp(46)));
        LinearLayout identityStatus=horizontal();
        identityStatus.setGravity(android.view.Gravity.CENTER_VERTICAL);
        identity.addView(identityStatus,new LinearLayout.LayoutParams(-1,-2));
        status = text("Disconnected", 13);
        status.setTextColor(0xffff8585);
        status.setSingleLine(true);
        status.setMaxWidth(dp(210));
        status.setEllipsize(android.text.TextUtils.TruncateAt.END);
        identityStatus.addView(status,new LinearLayout.LayoutParams(-2,-2));
        TextView separator=text("|",13);
        separator.setTextColor(0xff80919e);
        identityStatus.addView(separator,new LinearLayout.LayoutParams(-2,-2));
        profileStatus = text("Sorting profile: —",13);
        profileStatus.setTextColor(0xffb8a7f5);
        profileStatus.setSingleLine(true);
        profileStatus.setEllipsize(android.text.TextUtils.TruncateAt.END);
        identityStatus.addView(profileStatus,new LinearLayout.LayoutParams(0,-2,1));
        LinearLayout navigation=horizontal();
        header.addView(navigation,new LinearLayout.LayoutParams(-2,dp(48)));
        String[] titles={"Showcase","Controls","Connect","Logs","Override"};
        for(int i:new int[]{0,OVERRIDE_TAB,1,2,3}){
            final int tab=i;
            TextView label=text(titles[i],13);
            label.setGravity(android.view.Gravity.CENTER);
            label.setPadding(dp(10),0,dp(10),0);
            label.setFocusable(true);
            label.setOnClickListener(v->switchTab(tab));
            tabs[i]=label;
            navigation.addView(label,new LinearLayout.LayoutParams(-2,-1));
        }
        serialLines = Math.max(1, Math.min(100, getPreferences(MODE_PRIVATE).getInt("serial_lines",1)));
        gridHistory=getPreferences(MODE_PRIVATE).getBoolean("history_grid",false);
        main = horizontal();
        root.addView(main, new LinearLayout.LayoutParams(-1,0,1));
        serialScroll = new ScrollView(this);
        serialScroll.setBackgroundColor(0xff18252e);
        LinearLayout serialBody=vertical();
        serialTitle=text("ESP32 Serial Monitor (baud unavailable)",12);
        serialTitle.setTypeface(null,Typeface.BOLD);
        serialBody.addView(serialTitle);
        serialText = text("Waiting for logs",12);
        serialText.setTypeface(Typeface.MONOSPACE);
        serialText.setHorizontallyScrolling(false);
        serialBody.addView(serialText);
        serialScroll.addView(serialBody);
        root.addView(serialScroll,new LinearLayout.LayoutParams(-1,dp(42)));
        renderSerial();
        transport = getPreferences(MODE_PRIVATE).getBoolean("usb_transport",true) ? Transport.USB : Transport.ETHERNET;
        switchView(true);
        if(transport==Transport.USB) setConnectionStatus("USB · Connecting",0xffffcb77);
        else {setConnectionStatus("IP · Disconnected",0xffff8585);switchTab(2);}
    }

    @Override protected void onStart() {
        super.onStart();
        running = true;
        ui.post(tick);
    }
    @Override protected void onStop() {
        running = false;
        generation++;
        overrideWrite=false;connectedGeneration=-1;overrideFrameId="";
        overrideClasses=null;overrideMapKey="";renderOverride();
        ui.removeCallbacks(tick);
        super.onStop(); // Runtime preview lease expires without further writes.
    }
    @Override protected void onDestroy() {
        io.shutdownNow();
        super.onDestroy();
    }
    private int dp(int n) { return Math.round(n*getResources().getDisplayMetrics().density); }
    private LinearLayout vertical() { LinearLayout l=new LinearLayout(this); l.setOrientation(1); return l; }
    private LinearLayout horizontal() { LinearLayout l=new LinearLayout(this); l.setOrientation(0); return l; }
    private TextView text(String s, int size) {
        TextView v=new TextView(this); v.setText(s); v.setTextSize(size); v.setTextColor(Color.WHITE);
        v.setPadding(dp(4),dp(3),dp(4),dp(3)); return v;
    }
    private Button button(String s, Runnable r) {
        Button b=new Button(this); b.setText(s); b.setTextSize(12); b.setAllCaps(false);
        b.setMinHeight(dp(44)); b.setOnClickListener(v -> r.run()); return b;
    }

    private void chooseSerialLines() {
        EditText count = new EditText(this);
        count.setInputType(InputType.TYPE_CLASS_NUMBER);
        count.setSingleLine(true);
        count.setText(Integer.toString(serialLines));
        new AlertDialog.Builder(this).setTitle("ESP32 log lines (1–100)")
            .setView(count).setNegativeButton("Cancel",null)
            .setPositiveButton("Apply",(d,w)->{
                try {
                    int n=Integer.parseInt(count.getText().toString());
                    if(n<1||n>100)throw new NumberFormatException();
                    serialLines=n;
                    getPreferences(MODE_PRIVATE).edit().putInt("serial_lines",n).apply();
                    if(logCount!=null)logCount.setText("Displayed lines: "+n);
                    renderSerial();
                } catch(NumberFormatException e) {
                    Toast.makeText(this,"Enter a line count from 1 to 100",Toast.LENGTH_SHORT).show();
                }
            }).show();
    }

    private void renderSerial() {
        if(serialText==null)return;
        String serialStatus=serialSnapshot.optString("status","waiting");
        int baud=serialSnapshot.optInt("baud",0);
        String title="ESP32 Serial Monitor ("+(baud>0?baud+" baud":"baud unavailable")+")";
        serialTitle.setText(title);
        StringBuilder output=new StringBuilder();
        JSONArray lines=serialSnapshot.optJSONArray("lines");
        if(lines!=null) {
            for(int i=lines.length()-1;i>=Math.max(0,lines.length()-serialLines);i--){
                if(output.length()>0)output.append("\n");
                output.append(lines.optString(i));
            }
        }
        if(output.length()==0)output.append(serialStatus);
        String display=output.toString();
        if(!display.contentEquals(serialText.getText()))serialText.setText(display);
        if(logPageText!=null)logPageText.setText(title+"\n"+serialStatus+
            (serialSnapshot.optBoolean("simulated")?" · simulated":"")+"\n"+display);
        int height=dp(24+18*Math.min(serialLines,5));
        if(serialScroll.getLayoutParams().height!=height){
            serialScroll.getLayoutParams().height=height;
            serialScroll.requestLayout();
        }
    }

    private void connect() { switchTab(2); }

    private void renderConnect() {
        LinearLayout fields=vertical();
        fields.setPadding(dp(20),0,dp(20),0);
        RadioGroup options=new RadioGroup(this);
        RadioButton ethernet=new RadioButton(this), usb=new RadioButton(this);
        ethernet.setId(View.generateViewId()); usb.setId(View.generateViewId());
        ethernet.setText("IP / Ethernet"); usb.setText("Direct USB (ADB)");
        options.addView(ethernet); options.addView(usb);
        options.check(transport==Transport.USB?usb.getId():ethernet.getId());
        fields.addView(options);
        TextView hint=text("",12); fields.addView(hint);
        EditText input=new EditText(this);
        input.setSingleLine(true);
        input.setHint("Pi gateway token");
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        input.setText(token); fields.addView(input);
        Runnable updateHint=()->{
            boolean direct=options.getCheckedRadioButtonId()==usb.getId();
            hint.setText(direct?"Authorized USB debugging and ADB reverse; no token required."
                    :"Ethernet adapter: 10.77.0.1/30; Pi: 10.77.0.2.");
            input.setVisibility(direct?View.GONE:View.VISIBLE);
        };
        options.setOnCheckedChangeListener((group,id)->updateHint.run()); updateHint.run();
        main.addView(fields,new LinearLayout.LayoutParams(-1,-1));
        fields.addView(button("Connect",()->{
                boolean direct=options.getCheckedRadioButtonId()==usb.getId();
                String key=direct?"":input.getText().toString().trim();
                if (!direct && !key.matches("[A-Za-z0-9]{32,}")) { setConnectionStatus("IP · Invalid token",0xffff8585); return; }
                transport=direct?Transport.USB:Transport.ETHERNET;
                getPreferences(MODE_PRIVATE).edit().putBoolean("usb_transport",transport==Transport.USB).apply();
                generation++; connectedGeneration=-1; token=key; leaseAt=0; rowKey=""; cache.clear();
                overrideClasses=null; overrideMapKey=""; overrideFrameId=""; submittedId="";
                overrideMessage=""; overrideWrite=false;
                state=new JSONObject(); serialSnapshot=new JSONObject(); renderSerial(); if(live!=null) live.setImageDrawable(null);
                profileStatus.setText("Sorting profile: —");
                if(rows!=null) rows.removeAllViews();
                if(controlState!=null) controlState.setText("Waiting for fresh service state");
                setConnectionStatus(connectionLabel(transport)+" · Connecting",0xffffcb77);
                switchTab(0);
            }));
    }

    private String connectionLabel(Transport link){return link==Transport.USB?"USB":"IP";}
    private void setConnectionStatus(String value,int color){
        status.setText(value);
        status.setTextColor(color);
        status.setContentDescription(value);
    }
    private void switchView(boolean show){switchTab(show?0:1);}
    private void switchTab(int tab) {
        activeTab=tab; showcase=tab==0; leaseAt=0; rowKey=""; main.removeAllViews();
        overrideGrid=null; overrideStatus=null; overrideFeedback=null; overrideMode=null;
        overrideFrameId=""; overrideGridKey="";
        live=null; rows=null; controlState=null; commandResult=null; editor=null; logPageText=null; logCount=null;
        for(int i=0;i<tabs.length;i++){
            tabs[i].setSelected(i==tab);
            tabs[i].setBackgroundColor(i==tab?0xff304a5b:0xff18252e);
            tabs[i].setTextColor(i==tab?0xffffffff:0xffb9c8d3);
            tabs[i].setTypeface(null,i==tab?Typeface.BOLD:Typeface.NORMAL);
        }
        if(tab==2){renderConnect();return;}
        if(tab==3){
            LinearLayout page=vertical(); main.addView(page,new LinearLayout.LayoutParams(-1,-1));
            logCount=text("Displayed lines: "+serialLines,14);page.addView(logCount);
            page.addView(button("Configure displayed lines",this::chooseSerialLines));
            ScrollView scroll=new ScrollView(this);page.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
            logPageText=text("",12);logPageText.setTypeface(Typeface.MONOSPACE);scroll.addView(logPageText);
            renderSerial();return;
        }
        if(tab==OVERRIDE_TAB){renderOverridePage();return;}
        if (showcase) {
            LinearLayout left=vertical();
            main.addView(left,new LinearLayout.LayoutParams(0,-1,6));
            live=new ImageView(this); live.setBackgroundColor(Color.BLACK);
            live.setScaleType(ImageView.ScaleType.FIT_CENTER);
            left.addView(live,new LinearLayout.LayoutParams(-1,0,1));
            LinearLayout right=vertical();
            main.addView(right,new LinearLayout.LayoutParams(0,-1,4));
            LinearLayout historyHeader=horizontal();
            historyHeader.setGravity(android.view.Gravity.CENTER_VERTICAL);
            right.addView(historyHeader);
            TextView heading=text("SORTED OUTPUTS",13); heading.setTypeface(null,Typeface.BOLD);
            historyHeader.addView(heading,new LinearLayout.LayoutParams(0,-2,1));
            TextView list=text("List",12), grid=text("Grid",12);
            for(TextView option:new TextView[]{list,grid}){
                option.setGravity(android.view.Gravity.CENTER);
                option.setMinHeight(dp(36));
                option.setPadding(dp(8),0,dp(8),0);
                historyHeader.addView(option);
            }
            Runnable style=()->{
                list.setSelected(!gridHistory);grid.setSelected(gridHistory);
                list.setBackgroundColor(!gridHistory?0xff304a5b:0xff18252e);
                grid.setBackgroundColor(gridHistory?0xff304a5b:0xff18252e);
            };
            list.setOnClickListener(v->{setHistoryGrid(false);style.run();});
            grid.setOnClickListener(v->{setHistoryGrid(true);style.run();});
            style.run();
            historyScroll=new ScrollView(this);
            right.addView(historyScroll,new LinearLayout.LayoutParams(-1,0,1));
            rows=vertical(); historyScroll.addView(rows);
            renderRows();
        } else {
            live=null; rows=null;
            LinearLayout left=vertical();
            main.addView(left,new LinearLayout.LayoutParams(0,-1,4));
            controlState=text("Waiting for service state",13);
            ScrollView st=new ScrollView(this); st.addView(controlState);
            left.addView(st,new LinearLayout.LayoutParams(-1,0,1));
            LinearLayout modes=horizontal();
            for(String mode:new String[]{"automated","injectable","developer"})
                modes.addView(button("injectable".equals(mode)?"Override":mode,()->{if("injectable".equals(mode))switchTab(OVERRIDE_TAB);else sendConfirmed(obj("type","set_mode","mode",mode));}));
            left.addView(modes);
            LinearLayout right=vertical();
            main.addView(right,new LinearLayout.LayoutParams(0,-1,6));
            Spinner commands=new Spinner(this);
            String[] choices={"Select command","Get active profile","Apply profile","Queue classes","Clear queue","Queue policy","Fixed class","Submit pending class","Annotation","Continuous capture","Capture image","Lighting","Advanced JSON"};
            commands.setAdapter(new ArrayAdapter<>(this,android.R.layout.simple_spinner_dropdown_item,choices));
            right.addView(commands,new LinearLayout.LayoutParams(-1,dp(44)));
            editor=new EditText(this); editor.setTextSize(13); editor.setTypeface(Typeface.MONOSPACE);
            editor.setGravity(android.view.Gravity.TOP); editor.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE|InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
            editor.setHorizontallyScrolling(false);
            right.addView(editor,new LinearLayout.LayoutParams(-1,0,1));
            commandResult=text("Commands require explicit confirmation. No automatic write retries.",12);
            commandResult.setMaxLines(3);
            right.addView(commandResult);
            LinearLayout actions=horizontal();
            actions.addView(button("Read profile",()->send(obj("type","get_active"))));
            actions.addView(button("Send command",()->{
                try { sendConfirmed(new JSONObject(editor.getText().toString())); }
                catch(Exception e){ commandResult.setText("Invalid JSON: "+e.getMessage()); }
            }));
            right.addView(actions);
            commands.setOnItemSelectedListener(new android.widget.AdapterView.OnItemSelectedListener(){
                public void onNothingSelected(android.widget.AdapterView<?> p){}
                public void onItemSelected(android.widget.AdapterView<?> p, View v,int pos,long id){
                    if(pos==0) return;
                    JSONObject j=template(pos);
                    if(j!=null) try { editor.setText(j.toString(2)); } catch(Exception ignored){}
                }
            });
            renderControlState();
        }
    }

    private JSONObject obj(Object... values) {
        JSONObject j=new JSONObject();
        try { for(int i=0;i<values.length;i+=2) j.put((String)values[i],values[i+1]); }
        catch(JSONException e){throw new IllegalArgumentException(e);}
        return j;
    }
    private JSONObject template(int pos) {
        JSONObject inj=state.optJSONObject("injection");
        if(inj==null) inj=new JSONObject();
        JSONObject pending=inj.optJSONObject("pending");
        String dir=inj.optString("continuous_directory","/var/lib/small-item-classifier/datasets/continuous");
        switch(pos){
            case 1:return obj("type","get_active");
            case 2:return obj("type","get_active"); // Read profile first; response becomes apply draft.
            case 3:return obj("type","enqueue_classes","classes",new JSONArray().put(0));
            case 4:return obj("type","clear_queue");
            case 5:return obj("type","set_queue_policy","policy",inj.optString("queue_policy","fifo"));
            case 6:return obj("type","set_fixed_class","enabled",false,"class_id",0);
            case 7:return obj("type","submit_class","request_id",pending==null?"":pending.optString("id"),"class_id",0,"object_id","","bbox",JSONObject.NULL);
            case 8:return obj("type","set_annotation","enabled",inj.optBoolean("annotation_enabled"),"directory",inj.optString("annotation_directory","/var/lib/small-item-classifier/datasets/injection"),"trust_injected_labels",false,"capture_group",inj.optString("capture_group"));
            case 9:return obj("type","set_continuous","enabled",false,"directory",dir,"interval_s",inj.optDouble("continuous_interval_s",1));
            case 10:return obj("type","capture_image","directory",dir);
            case 11:return obj("type","get_active"); // Copy active profile.config.lighting into set_lighting.
            default:return null;
        }
    }

    private HttpURLConnection connection(String path, String key, Transport link) throws IOException {
        URL url=new URL(link.base+path);
        HttpURLConnection c=null;
        if(link==Transport.USB){
            // Device localhost is forwarded to Pi localhost by authorized USB ADB.
            // Explicitly bypass configured HTTP proxies and do not use a Wi-Fi route.
            c=(HttpURLConnection)url.openConnection(Proxy.NO_PROXY);
        }else{
            ConnectivityManager cm=(ConnectivityManager)getSystemService(CONNECTIVITY_SERVICE);
            for(Network n:cm.getAllNetworks()){
                NetworkCapabilities caps=cm.getNetworkCapabilities(n);
                if(caps!=null && caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET)){
                    c=(HttpURLConnection)n.openConnection(url,Proxy.NO_PROXY); break;
                }
            }
            if(c==null)throw new IOException("No Ethernet network");
        }
        c.setConnectTimeout(1500); c.setReadTimeout(3500); c.setInstanceFollowRedirects(false);
        if(link==Transport.USB) c.setRequestProperty("X-SIC-USB","1");
        else c.setRequestProperty("Authorization","Bearer "+key);
        c.setRequestProperty("Connection","close");
        return c;
    }
    private byte[] request(String path,String key,JSONObject message,Transport link) throws Exception {
        HttpURLConnection c=connection(path,key,link);
        try{
            if(message!=null){
                byte[] bytes=message.toString().getBytes(StandardCharsets.UTF_8);
                c.setRequestMethod("POST"); c.setDoOutput(true); c.setFixedLengthStreamingMode(bytes.length);
                c.setRequestProperty("Content-Type","application/json");
                try(OutputStream out=c.getOutputStream()){out.write(bytes);}
            }
            int code=c.getResponseCode();
            if(code!=200) throw new IOException("HTTP "+code);
            try(InputStream in=c.getInputStream();ByteArrayOutputStream out=new ByteArrayOutputStream()){
                byte[] buf=new byte[8192]; int n;
                while((n=in.read(buf))!=-1){out.write(buf,0,n);if(out.size()>8*1024*1024)throw new IOException("response too large");}
                return out.toByteArray();
            }
        }finally{c.disconnect();}
    }
    private JSONObject json(byte[] b)throws Exception{return new JSONObject(new String(b,StandardCharsets.UTF_8));}
    private void sendConfirmed(JSONObject j){
        if("get_active".equals(j.optString("type"))){send(j);return;}
        new AlertDialog.Builder(this).setTitle("Send live control command?")
            .setMessage(j.optString("type")+" may change sorting or physical outputs. Confirm safe machine state.")
            .setNegativeButton("Cancel",null).setPositiveButton("Send",(d,w)->send(j)).show();
    }
    private void send(JSONObject j){
        if(transport==Transport.ETHERNET && token.isEmpty()){connect();return;}
        if(connectedGeneration!=generation){if(commandResult!=null)commandResult.setText("Wait for fresh state before sending a command.");return;}
        final String key=token; final int g=generation; final Transport link=transport;
        io.execute(()->{
            if(g!=generation || !running)return;
            try{
                JSONObject result=json(request("/v1/control",key,j,link));
                ui.post(()->{
                    if(g!=generation||!running||activeTab!=1||commandResult==null)return;
                    commandResult.setText(result.optBoolean("ok")?"Acknowledged":"Rejected: "+result.optString("error"));
                    if(result.optBoolean("ok")&&result.has("profile")){
                        try{editor.setText(obj("type","apply_profile","profile",result.getJSONObject("profile"),"ack_class_map_change",false).toString(2));}
                        catch(Exception ignored){}
                    }
                    if(result.optBoolean("ok")&&"apply_profile".equals(j.optString("type")))
                        commandResult.setText("Apply acknowledged. Read profile to verify active configuration.");
                });
            }catch(Exception e){ui.post(()->{if(g==generation&&running&&activeTab==1&&commandResult!=null)commandResult.setText("Unconfirmed: "+e.getMessage()+"; read state before retrying.");});}
        });
    }
    private JSONObject injection(JSONObject s){
        JSONObject i=s.optJSONObject("injection");
        return i==null?new JSONObject():i;
    }
    private String pendingId(JSONObject s){
        JSONObject p=injection(s).optJSONObject("pending");
        return p==null?"":p.optString("id","");
    }
    private boolean manualOnly(JSONObject i){
        JSONArray q=i.optJSONArray("queue");
        return q!=null&&q.length()==0&&i.has("fixed_class")&&i.isNull("fixed_class");
    }
    private String mapKey(JSONObject s){
        String map=s.optString("class_map_id","");
        return map.isEmpty()?"":s.optString("boot_id")+":"+map;
    }
    private JSONArray readClasses(JSONObject reply) throws JSONException {
        if(!reply.optBoolean("ok"))throw new JSONException("Active profile unavailable");
        JSONArray raw=reply.getJSONObject("profile").getJSONObject("config")
            .getJSONObject("classifier").getJSONArray("classes");
        TreeMap<Integer,String> byId=new TreeMap<>();
        for(int n=0;n<raw.length();n++){
            JSONObject c=raw.getJSONObject(n);
            int id=c.getInt("id");
            String label=c.getString("label");
            if(id<0||label.trim().isEmpty()||byId.put(id,label)!=null)
                throw new JSONException("Invalid class map");
        }
        if(!byId.containsKey(0))byId.put(0,"Unknown / Reject");
        JSONArray result=new JSONArray();
        for(Map.Entry<Integer,String> c:byId.entrySet())
            result.put(obj("id",c.getKey(),"label",c.getValue()));
        return result;
    }
    private void renderOverridePage(){
        LinearLayout left=vertical();
        main.addView(left,new LinearLayout.LayoutParams(0,-1,6));
        live=new ImageView(this);live.setBackgroundColor(Color.BLACK);
        live.setScaleType(ImageView.ScaleType.FIT_CENTER);
        left.addView(live,new LinearLayout.LayoutParams(-1,0,1));
        LinearLayout right=vertical();
        main.addView(right,new LinearLayout.LayoutParams(0,-1,4));
        TextView title=text("OVERRIDE · MANUAL CLASSIFICATION",14);
        title.setTypeface(null,Typeface.BOLD);right.addView(title);
        overrideMode=button("Enable Override",this::confirmOverrideMode);
        right.addView(overrideMode);
        overrideStatus=text("Waiting for service state",13);right.addView(overrideStatus);
        ScrollView scroll=new ScrollView(this);
        right.addView(scroll,new LinearLayout.LayoutParams(-1,0,1));
        overrideGrid=vertical();scroll.addView(overrideGrid);
        overrideFeedback=text("",12);right.addView(overrideFeedback);
        renderOverride();
    }
    private void confirmOverrideMode(){
        if(connectedGeneration!=generation||!state.optBoolean("ready")||overrideWrite)return;
        boolean enabled="injectable".equals(injection(state).optString("mode"));
        if(!pendingId(state).isEmpty()||(!enabled&&!manualOnly(injection(state))))return;
        String mode=enabled?"automated":"injectable";
        new AlertDialog.Builder(this).setTitle(enabled?"Return to Automated?":"Enable Override?")
            .setMessage("Changes live sorting. Confirm the mechanism is idle and safe.")
            .setNegativeButton("Cancel",null).setPositiveButton("Confirm",(d,w)->{
                if(activeTab!=OVERRIDE_TAB||connectedGeneration!=generation||!state.optBoolean("ready")||overrideWrite
                    ||!pendingId(state).isEmpty()||(!enabled&&!manualOnly(injection(state))))return;
                if(enabled!="injectable".equals(injection(state).optString("mode")))return;
                sendOverride(obj("type","set_mode","mode",mode),"");
            }).show();
    }
    private void renderOverride(){
        if(overrideGrid==null)return;
        JSONObject i=injection(state);
        boolean connected=connectedGeneration==generation&&state.optBoolean("ready");
        boolean enabled="injectable".equals(i.optString("mode"));
        boolean manual=manualOnly(i);
        String id=pendingId(state);
        boolean usable=connected&&enabled&&manual&&!overrideWrite&&!id.isEmpty()
            &&id.equals(overrideFrameId)&&!id.equals(submittedId)&&overrideClasses!=null;
        overrideMode.setText(enabled?"Return to Automated":"Enable Override");
        overrideMode.setEnabled(connected&&!overrideWrite&&id.isEmpty()&&(enabled||manual));
        String message=!connected?"Waiting for fresh service state":
            !manual?"Queue or fixed class active — clear in Controls before manual sorting":
            !enabled?"Enable Override to require manual classification":
            overrideWrite?"Sending command…":id.isEmpty()?"Waiting for ESP32 sorting request":
            id.equals(submittedId)?"Selection sent or unconfirmed — waiting for next request":
            !id.equals(overrideFrameId)?"Waiting for matching camera frame":
            overrideClasses==null?"Loading active classifications":"Select the current item";
        overrideStatus.setText(message);
        overrideFeedback.setText(overrideMessage);
        String signature=usable+":"+id+":"+(overrideClasses==null?"":overrideClasses.toString());
        if(signature.equals(overrideGridKey))return;
        overrideGridKey=signature;overrideGrid.removeAllViews();
        if(overrideClasses==null){overrideGrid.addView(text("No verified class map",12));return;}
        LinearLayout line=null;
        for(int n=0;n<overrideClasses.length();n++){
            JSONObject c=overrideClasses.optJSONObject(n);
            if(c==null)continue;
            if(n%2==0){line=horizontal();overrideGrid.addView(line,new LinearLayout.LayoutParams(-1,-2));}
            final int classId=c.optInt("id");
            Button tile=button(classId+" · "+c.optString("label"),()->selectOverride(id,classId));
            tile.setMinHeight(dp(62));tile.setEnabled(usable);
            LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,-2,1);
            p.setMargins(dp(2),dp(2),dp(2),dp(2));line.addView(tile,p);
        }
        if(line!=null&&overrideClasses.length()%2!=0)line.addView(new View(this),new LinearLayout.LayoutParams(0,1,1));
    }
    private void selectOverride(String id,int classId){
        if(activeTab!=OVERRIDE_TAB||connectedGeneration!=generation||!state.optBoolean("ready")
            ||overrideWrite||id.isEmpty()||!id.equals(pendingId(state))||!id.equals(overrideFrameId)
            ||id.equals(submittedId)||!manualOnly(injection(state))
            ||!"injectable".equals(injection(state).optString("mode")))return;
        submittedId=id;
        sendOverride(obj("type","submit_class","request_id",id,"class_id",classId),id);
    }
    private void sendOverride(JSONObject message,String id){
        if(overrideWrite)return;
        overrideWrite=true;overrideMessage="Sending…";renderOverride();
        final int g=generation;final String key=token;final Transport link=transport;
        io.execute(()->{
            String feedback;
            try{
                if(g!=generation||!running)throw new IOException("Connection changed");
                JSONObject result=json(request("/v1/control",key,message,link));
                feedback=result.optBoolean("ok")?(id.isEmpty()?"Mode acknowledged":"Class acknowledged"):
                    "Rejected: "+result.optString("error");
            }catch(Exception e){feedback="Unconfirmed: "+e.getMessage()+"; check service state. No automatic retry.";}
            final String outcome=feedback;
            ui.post(()->{
                if(g!=generation||!running)return;
                overrideWrite=false;overrideMessage=outcome;overrideFrameId="";
                connectedGeneration=-1;renderOverride();
            });
        });
    }

    private void poll(){
        busy=true; final int g=generation; final String key=token; final boolean show=showcase;
        final boolean override=activeTab==OVERRIDE_TAB; final Transport link=transport;
        final String knownMap=overrideMapKey; final JSONArray knownClasses=overrideClasses;
        final Set<String> known=new HashSet<>(cache.keySet());
        final long lastLease=leaseAt;
        final int requestedLines=serialLines;
        io.execute(()->{
            try{
                if(g!=generation||!running){ui.post(()->busy=false);return;}
                // Logs remain available even when the classifier state is stale.
                JSONObject logs;
                try {
                    logs=json(request("/v1/serial-logs?lines="+requestedLines,key,null,link));
                } catch(Exception e) {
                    logs=obj("status","unavailable","lines",new JSONArray());
                }
                final JSONObject receivedLogs=logs;
                ui.post(()->{
                    if(g==generation&&running){serialSnapshot=receivedLogs;renderSerial();}
                });
                JSONObject s=json(request("/v1/state",key,null,link));
                JSONObject inj=s.optJSONObject("injection");
                boolean automated=inj!=null&&"automated".equals(inj.optString("mode"));
                long renewal=lastLease;
                if(g==generation&&running&&show&&automated&&android.os.SystemClock.elapsedRealtime()-lastLease>7000){
                    JSONObject ack=json(request("/v1/control",key,obj("type","set_showcase_preview","enabled",true),link));
                    if(ack.optBoolean("ok"))renewal=android.os.SystemClock.elapsedRealtime();
                }
                JSONArray classes=knownClasses;
                String currentMap=mapKey(s);
                if(override&&(classes==null||currentMap.isEmpty()||!currentMap.equals(knownMap))){
                    try{classes=readClasses(json(request("/v1/control",key,obj("type","get_active"),link)));}
                    catch(Exception e){classes=null;}
                }
                Bitmap frame=null;
                if(show||override)try{
                    byte[] raw=request("/v1/preview",key,null,link);
                    frame=BitmapFactory.decodeByteArray(raw,0,raw.length);
                }catch(Exception ignored){}
                String verifiedFrameId="";
                if(override&&frame!=null&&!pendingId(s).isEmpty()){
                    JSONObject after=json(request("/v1/state",key,null,link));
                    if(pendingId(s).equals(pendingId(after))&&s.optString("boot_id").equals(after.optString("boot_id")))
                        verifiedFrameId=pendingId(s);
                }
                final JSONArray receivedClasses=classes;
                final String receivedMap=currentMap, receivedFrameId=verifiedFrameId;
                Map<String,Bitmap> incoming=new HashMap<>();
                JSONArray history=s.optJSONArray("sort_history");
                if(show&&history!=null)for(int i=0;i<history.length()&&incoming.size()<3;i++){
                    JSONObject row=history.optJSONObject(i); if(row==null)continue;
                    String name=row.optString("image","");
                    if(!name.matches("sort-[a-f0-9]{12}-[0-9]+\\.jpg")||known.contains(name))continue;
                    try{
                        Bitmap b;
                        try{
                            byte[] raw=request("/v1/history/"+name+"?view=crop",key,null,link);
                            b=BitmapFactory.decodeByteArray(raw,0,raw.length);
                        }catch(Exception oldGateway){
                            byte[] raw=request("/v1/history/"+name,key,null,link);
                            b=cropHistory(BitmapFactory.decodeByteArray(raw,0,raw.length),row);
                        }
                        if(b!=null)incoming.put(name,b);
                    }catch(Exception ignored){}
                }
                final Bitmap f=frame;final long next=renewal;
                ui.post(()->{
                    busy=false;if(g!=generation||!running)return;
                    state=s;connectedGeneration=g;leaseAt=next;cache.putAll(incoming);
                    Set<String> active=new HashSet<>();
                    if(history!=null)for(int i=0;i<history.length();i++){JSONObject r=history.optJSONObject(i);if(r!=null)active.add(r.optString("image"));}
                    cache.keySet().retainAll(active);
                    setConnectionStatus(connectionLabel(link)+" · "+(s.optBoolean("simulated")?"SIMULATED":"Connected"),
                        s.optBoolean("simulated")?0xffffcb77:0xff8ddca2);
                    profileStatus.setText("Sorting profile: "+s.optString("profile_name","—"));
                    if(activeTab==OVERRIDE_TAB){
                        if(override){
                            overrideClasses=receivedClasses;overrideMapKey=receivedMap;overrideFrameId=receivedFrameId;
                            if(live!=null)live.setImageBitmap(f);
                        }else{
                            overrideClasses=null;overrideMapKey="";overrideFrameId="";
                        }
                        renderOverride();
                    }else if(showcase){
                        if(live!=null)live.setImageBitmap(show?f:null);
                        renderRows();
                    }else renderControlState();
                });
            }catch(Exception e){ui.post(()->{
                busy=false;if(g!=generation||!running)return;
                connectedGeneration=-1;overrideFrameId="";overrideClasses=null;overrideMapKey="";
                renderOverride();
                setConnectionStatus(connectionLabel(link)+" · Disconnected · "+e.getMessage(),0xffff8585);
                profileStatus.setText("Sorting profile: —");
                if(live!=null)live.setImageDrawable(null);
                if(controlState!=null)controlState.setText("Service state unavailable; do not assume a command succeeded.");
                leaseAt=0;
            });}
        });
    }
    private void renderControlState(){
        if(controlState==null)return;
        try{
            JSONObject i=state.optJSONObject("injection"), l=state.optJSONObject("led");
            controlState.setText("Profile: "+state.optString("profile_name")+"\nBackend: "+state.optString("backend")+"\nReady: "+state.optBoolean("ready")+"\nInjection:\n"+(i==null?"—":i.toString(2))+"\nLED:\n"+(l==null?"—":l.toString(2)));
        }catch(Exception ignored){}
    }
    private void setHistoryGrid(boolean enabled){
        gridHistory=enabled;
        getPreferences(MODE_PRIVATE).edit().putBoolean("history_grid",enabled).apply();
        rowKey="";renderRows();
    }
    private Bitmap cropHistory(Bitmap b,JSONObject row){
        if(b==null)return null;
        JSONArray crop=row.optJSONArray("decision_crop");
        if(crop==null||crop.length()!=4)return b;
        JSONArray size=row.optJSONArray("decision_frame_size");
        double fw=size==null?b.getWidth():size.optDouble(0,b.getWidth());
        double fh=size==null?b.getHeight():size.optDouble(1,b.getHeight());
        if(fw<=0||fh<=0)return null;
        int x=Math.max(0,(int)Math.floor(crop.optDouble(0)*b.getWidth()/fw));
        int y=Math.max(0,(int)Math.floor(crop.optDouble(1)*b.getHeight()/fh));
        int right=Math.min(b.getWidth(),(int)Math.ceil((crop.optDouble(0)+crop.optDouble(2))*b.getWidth()/fw));
        int bottom=Math.min(b.getHeight(),(int)Math.ceil((crop.optDouble(1)+crop.optDouble(3))*b.getHeight()/fh));
        if(right<=x||bottom<=y)return null;
        return Bitmap.createBitmap(b,x,y,right-x,bottom-y);
    }
    private void renderRows(){
        if(rows==null)return;
        JSONArray a=state.optJSONArray("sort_history");
        String signature=gridHistory+":"+state.optString("boot_id")+":"+(a==null?"":a.toString())+":"+cache.keySet();
        if(signature.equals(rowKey))return; rowKey=signature;
        int y=historyScroll.getScrollY(); rows.removeAllViews();
        if(a==null||a.length()==0){rows.addView(text("Waiting for completed sorts",14));return;}
        if(gridHistory){renderGrid(a);historyScroll.post(()->historyScroll.scrollTo(0,y));return;}
        for(int i=0;i<a.length();i++){
            JSONObject r=a.optJSONObject(i);if(r==null)continue;
            LinearLayout item=horizontal(); item.setPadding(dp(2),dp(4),dp(2),dp(4));
            item.setBackgroundColor(i%2==0?0xff1e2b35:0xff14212a);
            Bitmap b=cache.get(r.optString("image"));
            ImageView image=new ImageView(this);image.setScaleType(ImageView.ScaleType.FIT_CENTER);image.setImageBitmap(b);
            item.addView(image,new LinearLayout.LayoutParams(dp(86),dp(66)));
            LinearLayout captions=vertical();item.addView(captions,new LinearLayout.LayoutParams(0,-2,1));
            TextView name=text("#"+r.optInt("number")+"  "+r.optInt("class_id")+" · "+r.optString("label"),14);name.setTypeface(null,Typeface.BOLD);captions.addView(name);
            String extra=r.optString("decision_kind")+" · "+r.optString("source");
            if(r.has("decision_mean_hue"))extra+=" · H "+r.optString("decision_mean_hue");
            if(b==null)extra+="\nImage "+r.optString("image_status","unavailable");
            captions.addView(text(extra,11));
            rows.addView(item,new LinearLayout.LayoutParams(-1,-2));
        }
        historyScroll.post(()->historyScroll.scrollTo(0,y));
    }
    private void renderGrid(JSONArray a){
        final int columns=3;
        LinearLayout line=null;
        int count=0;
        for(int i=0;i<a.length();i++){
            JSONObject r=a.optJSONObject(i);if(r==null)continue;
            if(count%columns==0){line=horizontal();rows.addView(line,new LinearLayout.LayoutParams(-1,-2));}
            LinearLayout tile=vertical();tile.setPadding(dp(3),dp(3),dp(3),dp(3));
            tile.setBackgroundColor(0xff1e2b35);
            LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,-2,1);p.setMargins(dp(2),dp(2),dp(2),dp(2));
            line.addView(tile,p);
            ImageView image=new ImageView(this);image.setScaleType(ImageView.ScaleType.FIT_CENTER);
            image.setImageBitmap(cache.get(r.optString("image")));
            tile.addView(image,new LinearLayout.LayoutParams(-1,dp(86)));
            TextView name=text(r.optInt("class_id")+" · "+r.optString("label"),12);
            name.setGravity(android.view.Gravity.CENTER);name.setMaxLines(2);
            tile.addView(name,new LinearLayout.LayoutParams(-1,-2));
            count++;
        }
        if(line!=null)for(int i=count%columns;i>0&&i<columns;i++){
            View blank=new View(this);LinearLayout.LayoutParams p=new LinearLayout.LayoutParams(0,1,1);
            p.setMargins(dp(2),dp(2),dp(2),dp(2));line.addView(blank,p);
        }
    }
}
