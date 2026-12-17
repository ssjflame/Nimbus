// Makes the app window see-through (wallpaper blur) for the Transparent appearance setting.

package app.nimbus.android.ui.theme

import android.app.Activity
import android.graphics.PixelFormat
import android.graphics.drawable.ColorDrawable
import android.os.Build
import android.view.WindowManager
import app.nimbus.android.R

/** Transparent appearance (Settings → Appearance): the home-screen wallpaper shows through the Nimbus window, blurred
 *  where the phone can blur what's behind a window (Android 12+ with cross-window blur on), plainly see-through
 *  elsewhere. Colours carry the alpha (Nimbus.apply); this only stops the window painting a solid background.
 *  Not used on TVs (no wallpaper there) or in the player (video stays opaque). */
object GlassWindow {
    /** Can this device blur what's behind a window right now? */
    fun canBlur(activity: Activity): Boolean =
        Build.VERSION.SDK_INT >= 31 && (activity.getSystemService(WindowManager::class.java)?.isCrossWindowBlurEnabled == true)

    fun apply(activity: Activity, on: Boolean, blur: Boolean) {
        val w = activity.window ?: return
        if (on) {
            w.setFormat(PixelFormat.TRANSLUCENT)
            w.setBackgroundDrawable(ColorDrawable(android.graphics.Color.TRANSPARENT))
            w.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WALLPAPER)
            if (Build.VERSION.SDK_INT >= 31) {
                if (blur && canBlur(activity)) {
                    w.addFlags(WindowManager.LayoutParams.FLAG_BLUR_BEHIND)
                    w.attributes = w.attributes.also { it.blurBehindRadius = 64 }
                } else {
                    w.clearFlags(WindowManager.LayoutParams.FLAG_BLUR_BEHIND)
                }
            }
        } else {
            w.clearFlags(WindowManager.LayoutParams.FLAG_SHOW_WALLPAPER)
            if (Build.VERSION.SDK_INT >= 31) w.clearFlags(WindowManager.LayoutParams.FLAG_BLUR_BEHIND)
            w.setBackgroundDrawableResource(R.color.nimbus_bg)
            w.setFormat(PixelFormat.OPAQUE)
        }
    }
}
