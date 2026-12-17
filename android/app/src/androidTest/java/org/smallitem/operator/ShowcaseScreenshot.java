package org.smallitem.operator;

import android.app.Activity;
import android.app.Instrumentation;
import android.content.Intent;
import android.graphics.Bitmap;
import android.os.Bundle;
import android.widget.*;
import org.json.*;
import java.io.*;
import java.lang.reflect.*;


/** Instrumented screenshot of the real Activity with explicitly synthetic data.
 * Also tests the real HTTP client over emulator ADB reverse; no machine hardware commands.
 */
public final class ShowcaseScreenshot extends Instrumentation {
    @Override public void onCreate(Bundle args) {
        super.onCreate(args);
        start();
    }
    private Field field(String name) throws Exception {
        Field f=MainActivity.class.getDeclaredField(name);
        f.setAccessible(true);
        return f;
    }
    private TextView findLabel(android.view.View view,String label){
        if(view instanceof TextView && label.contentEquals(((TextView)view).getText()))return (TextView)view;
        if(view instanceof android.view.ViewGroup){
            android.view.ViewGroup group=(android.view.ViewGroup)view;
            for(int i=0;i<group.getChildCount();i++){
                TextView result=findLabel(group.getChildAt(i),label);
                if(result!=null)return result;
            }
        }
        return null;
    }
    private Bitmap capture(Activity activity,String name)throws Exception{
        Bitmap screen=getUiAutomation().takeScreenshot();
        if(screen==null||screen.getWidth()<=screen.getHeight())throw new AssertionError("Expected landscape screenshot");
        File dest=new File(getTargetContext().getExternalFilesDir(null),name);
        try(FileOutputStream out=new FileOutputStream(dest)){
            if(!screen.compress(Bitmap.CompressFormat.PNG,100,out))throw new IOException("PNG failed");
        }
        return screen;
    }
    @Override public void onStart() {
        Bundle result=new Bundle();
        try {
            Intent launch=new Intent(getTargetContext(),MainActivity.class);
            launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            Activity a=startActivitySync(launch);
            waitForIdleSync();
            Class<?> transportType=Class.forName("org.smallitem.operator.MainActivity$Transport");
            Object usb=null;
            for(Object item:transportType.getEnumConstants()){
                if("USB".equals(item.toString()))usb=item;
            }
            if(usb==null)throw new AssertionError("USB transport missing");
            Method request=MainActivity.class.getDeclaredMethod("request",String.class,String.class,JSONObject.class,transportType);
            request.setAccessible(true);
            byte[] response=(byte[])request.invoke(a,"/v1/capabilities","",null,usb);
            JSONObject capabilities=new JSONObject(new String(response,java.nio.charset.StandardCharsets.UTF_8));
            if(!"usb-adb".equals(capabilities.optString("transport"))||!capabilities.optBoolean("simulated")||!capabilities.optBoolean("usb_no_token"))
                throw new AssertionError("USB reverse response mismatch");
            final Throwable[] error={null};
            final boolean[] ready={false};
            long deadline=android.os.SystemClock.elapsedRealtime()+25000;
            while(android.os.SystemClock.elapsedRealtime()<deadline){
                runOnMainSync(()->{
                    try{
                        JSONObject state=(JSONObject)field("state").get(a);
                        JSONArray history=state.optJSONArray("sort_history");
                        ready[0]=state.optBoolean("simulated")&&history!=null&&history.length()>=3
                            &&((ImageView)field("live").get(a)).getDrawable()!=null
                            &&!((java.util.Map<?,?>)field("cache").get(a)).isEmpty();
                    }catch(Throwable e){error[0]=e;}
                });
                if(error[0]!=null)throw new RuntimeException(error[0]);
                if(ready[0])break;
                android.os.SystemClock.sleep(500);
            }
            if(!ready[0])throw new AssertionError("Simulator live preview/history not received");
            waitForIdleSync();
            Bitmap screen=capture(a,"showcase.png");
            runOnMainSync(()->{
                try {
                    String art=(String)field("LOGO").get(null);
                    String[] lines=art.split("\\n");
                    if(lines.length!=5)throw new AssertionError("Logo row count");
                    String stripe="// // //";
                    int column=lines[0].lastIndexOf(stripe);
                    for(String line:lines){
                        if(!line.startsWith(stripe)||line.lastIndexOf(stripe)!=column||
                            line.length()!=lines[0].length())
                            throw new AssertionError("Logo stripes not aligned");
                    }
                    TextView logo=findLabel(a.getWindow().getDecorView(),art);
                    if(logo==null||logo.getLayout()==null||logo.getLayout().getLineCount()!=5)
                        throw new AssertionError("Logo missing or wrapped");
                    android.text.Layout layout=logo.getLayout();
                    float rightX=layout.getPrimaryHorizontal(column);
                    int offset=0;
                    for(String line:lines){
                        if(Math.abs(layout.getPrimaryHorizontal(offset+column)-rightX)>1)
                            throw new AssertionError("Rendered stripe columns differ");
                        offset+=line.length()+1;
                    }
                    TextView status=(TextView)field("status").get(a);
                    TextView profile=(TextView)field("profileStatus").get(a);
                    if(status.getParent()!=profile.getParent()||
                        status.getCurrentTextColor()==profile.getCurrentTextColor())
                        throw new AssertionError("Status/profile must share a row and have different colors");
                    TextView[] tabs=(TextView[])field("tabs").get(a);
                    String[] labels={"Showcase","Controls","Connect","Logs"};
                    for(int i=0;i<4;i++){
                        if(!labels[i].contentEquals(tabs[i].getText()))throw new AssertionError("Incorrect tab");
                        tabs[i].performClick();
                        if(!tabs[i].isSelected())throw new AssertionError("Tab not selected");
                    }
                    tabs[0].performClick();
                    TextView grid=findLabel(a.getWindow().getDecorView(),"Grid");
                    if(grid==null||!grid.performClick()||!grid.isSelected())throw new AssertionError("Grid control unavailable");
                    if(!(Boolean)field("gridHistory").get(a))throw new AssertionError("Grid not selected");
                }catch(Throwable e){error[0]=e;}
            });
            if(error[0]!=null)throw new RuntimeException(error[0]);
            android.os.SystemClock.sleep(2000);
            waitForIdleSync();
            capture(a,"showcase-grid.png");
            // The endpoint was positively identified as a simulator above.
            runOnMainSync(()->{
                try { ((TextView[])field("tabs").get(a))[4].performClick(); }
                catch(Throwable e){error[0]=e;}
            });
            if(error[0]!=null)throw new RuntimeException(error[0]);
            JSONObject mode=new JSONObject().put("type","set_mode").put("mode","injectable");
            JSONObject ack=new JSONObject(new String((byte[])request.invoke(a,"/v1/control","",mode,usb),java.nio.charset.StandardCharsets.UTF_8));
            if(!ack.optBoolean("ok"))throw new AssertionError("Cannot activate simulated Override");
            try {
                JSONObject trigger=new JSONObject().put("action","sort");
                ack=new JSONObject(new String((byte[])request.invoke(a,"/v1/dev/simulator","",trigger,usb),java.nio.charset.StandardCharsets.UTF_8));
                if(!ack.optBoolean("ok"))throw new AssertionError("Cannot trigger simulated sort");
                ready[0]=false;
                deadline=android.os.SystemClock.elapsedRealtime()+10000;
                while(android.os.SystemClock.elapsedRealtime()<deadline){
                    runOnMainSync(()->{
                        try{
                            TextView tile=findLabel(a.getWindow().getDecorView(),"3 · Yellow");
                            ready[0]=tile!=null&&tile.isEnabled()
                                &&findLabel(a.getWindow().getDecorView(),"0 · Unknown / Reject")!=null
                                &&((ImageView)field("live").get(a)).getDrawable()!=null
                                &&((TextView)field("serialTitle").get(a)).getText().toString().contains("ESP32 Serial Monitor");
                        }catch(Throwable e){error[0]=e;}
                    });
                    if(error[0]!=null)throw new RuntimeException(error[0]);
                    if(ready[0])break;
                    android.os.SystemClock.sleep(200);
                }
                if(!ready[0])throw new AssertionError("Override tiles or held preview unavailable");
                capture(a,"override.png");
                runOnMainSync(()->{
                    TextView tile=findLabel(a.getWindow().getDecorView(),"3 · Yellow");
                    if(tile==null||!tile.isEnabled()||!tile.performClick())error[0]=new AssertionError("Override tile could not be selected");
                });
                if(error[0]!=null)throw new RuntimeException(error[0]);
                ready[0]=false;
                deadline=android.os.SystemClock.elapsedRealtime()+5000;
                while(android.os.SystemClock.elapsedRealtime()<deadline){
                    runOnMainSync(()->{
                        try{
                            JSONObject state=(JSONObject)field("state").get(a);
                            JSONObject last=state.optJSONObject("last_result");
                            TextView tile=findLabel(a.getWindow().getDecorView(),"3 · Yellow");
                            ready[0]=state.optJSONObject("injection")!=null&&state.getJSONObject("injection").isNull("pending")
                                &&last!=null&&last.optInt("class_id")==3&&tile!=null&&!tile.isEnabled();
                        }catch(Throwable e){error[0]=e;}
                    });
                    if(error[0]!=null)throw new RuntimeException(error[0]);
                    if(ready[0])break;
                    android.os.SystemClock.sleep(200);
                }
                if(!ready[0])throw new AssertionError("Selected class was not consumed exactly as a pending response");
            } finally {
                request.invoke(a,"/v1/control","",new JSONObject().put("type","set_mode").put("mode","automated"),usb);
            }
            result.putString("stream","\nUSB reverse HTTP verified\nNative landscape screenshot: "+screen.getWidth()+"x"+screen.getHeight()+"\n");
            finish(Activity.RESULT_OK,result);
        }catch(Throwable e){
            result.putString("stream","\nScreenshot failed: "+android.util.Log.getStackTraceString(e)+"\n");
            finish(Activity.RESULT_CANCELED,result);
        }
    }
}
