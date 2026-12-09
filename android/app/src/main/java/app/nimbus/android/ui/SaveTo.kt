package app.nimbus.android.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import app.nimbus.android.data.Title

/**
 * "Save to…" (the list picker) can be asked for from anywhere a title is shown: the My List button on a title's page
 * and on Home's hero, or by holding a card. Whoever asks sets [title]; the picker is drawn once, by the main screen.
 */
object SaveTo {
    var title by mutableStateOf<Title?>(null)
}

/** Holding a card: the title's quick menu (same as the web's right-click ⋯ menu), drawn once by the main screen. */
object CardMenu {
    var title by mutableStateOf<Title?>(null)
}
