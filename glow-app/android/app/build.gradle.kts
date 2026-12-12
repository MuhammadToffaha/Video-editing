plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

fun prop(name: String, default: String = "") = (project.findProperty(name) as String?) ?: default

android {
    namespace = "studio.glow.app"
    compileSdk = 34

    defaultConfig {
        applicationId = "studio.glow.app"
        minSdk = 26
        targetSdk = 34
        versionCode = 1
        versionName = "1.0"
        buildConfigField("String", "SERVER_URL", "\"${prop("GLOW_SERVER_URL")}\"")
        buildConfigField("String", "APP_KEY", "\"${prop("GLOW_APP_KEY")}\"")
    }

    signingConfigs {
        // Only used when you pass your own keystore: -PGLOW_KEYSTORE=/path/key.jks -PGLOW_KEYSTORE_PASSWORD=... -PGLOW_KEY_ALIAS=... 
        if (prop("GLOW_KEYSTORE").isNotEmpty()) {
            create("release") {
                storeFile = file(prop("GLOW_KEYSTORE"))
                storePassword = prop("GLOW_KEYSTORE_PASSWORD")
                keyAlias = prop("GLOW_KEY_ALIAS")
                keyPassword = prop("GLOW_KEYSTORE_PASSWORD")
            }
        }
    }

    buildTypes {
        debug { manifestPlaceholders["cleartext"] = "true" }          // lets you test against http://10.0.2.2 / a LAN server
        release {
            manifestPlaceholders["cleartext"] = "false"               // production must be https
            isMinifyEnabled = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfigs.findByName("release")?.let { signingConfig = it }
        }
    }

    buildFeatures { compose = true; buildConfig = true }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2024.10.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.activity:activity-compose:1.9.3")
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.8.7")
    implementation("androidx.work:work-runtime-ktx:2.9.1")
}
