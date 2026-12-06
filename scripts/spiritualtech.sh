#!/bin/bash

# Colors for the terminal
CYAN='\033[0;36m'
GREEN='\033[0;32m'
WHITE='\033[1;37m'
NC='\033[0m' # No Color
BLOCK='█'

# Blinking cursor pause
blink_wait() {
    duration=$1
    count=0
    while [ $(echo "$count < $duration" | bc) -eq 1 ]; do
        echo -ne "${BLOCK}\r"
        sleep 0.3
        echo -ne " \r"
        sleep 0.3
        count=$(echo "$count + 0.6" | bc)
    done
}

# Function to type text across the screen
typewriter() {
    text="$1"
    delay=0.02
    for (( i=0; i<${#text}; i++ )); do
        echo -n "${text:$i:1}"
        sleep $delay
    done
    echo ""
}

clear

# --- Header ---
echo -e "${CYAN}"
typewriter "Initializing SpiritualTech Sequence..."
blink_wait 1.2
echo -e "${WHITE}"
typewriter "PROJECT: A Road Trip Across America"
typewriter "TIMELINE: Aug 11, 2024 - July 7, 2025"
typewriter "STATUS: 49 States | Accumulating Experience"
echo "------------------------------------------------"
blink_wait 0.7

# --- The Philosophy ---
echo -e "${GREEN}"
typewriter "The true value of the road isn't found on a map."
typewriter "It's found between what you're told... and what you see."
echo -e "${WHITE}"
blink_wait 0.5
echo ""
# --- Sub-Action A: The "High-Tech" Disconnect ---
echo -e "${WHITE}[ PROTOCOL A: REAL-WORLD RE-INTEGRATION ]${NC}"
typewriter "Target: Populations fully engrossed in digital silos."
typewriter "Action: Decoupling from the screen. Re-syncing with physical energy."
echo -ne "${CYAN}Link Status: [||||||||||          ] 50% Synchronized...${NC}\r"
sleep 0.9
echo -ne "${GREEN}Link Status: [||||||||||||||||||||] 100% Reality Verified.${NC}\n"
echo ""
blink_wait 0.8

# --- Sub-Action B: The "Tech-Removed" Empowerment ---
echo -e "${WHITE}[ PROTOCOL B: LITERACY EMPOWERMENT ]${NC}"
typewriter "Target: Populations removed from the digital evolution."
typewriter "Action: Providing the vocabulary of the future (AI/Quantum/Web3)."
echo -ne "${CYAN}Link Status: [||||||||||          ] 50% Knowledge Transfer...${NC}\r"
sleep 0.9
echo -ne "${GREEN}Link Status: [||||||||||||||||||||] 100% Literacy Enabled.${NC}\n"
echo ""
blink_wait 1.2

# --- The Route Simulation ---
echo -e "${CYAN}Executing Route Log...${NC}"
states=("Florida" "Alabama" "Louisiana" "Mississippi" "Arkansas" "Oklahoma" "Texas" "New Mexico" "Colorado" "Wyoming" "Utah" "Arizona" "California" "Nevada" "Oregon" "Washington" "Alaska" "Idaho" "Montana" "North Dakota" "South Dakota" "Minnesota" "Wisconsin" "Illinois" "Iowa" "Nebraska" "Kansas" "Missouri" "Kentucky" "Tennessee" "Georgia" "Virginia" "West Virginia" "Pennsylvania" "Ohio" "Indiana" "Michigan" "New York" "Vermont" "New Hampshire" "Maine" "Massachusetts" "Rhode Island" "Connecticut" "New Jersey" "Delaware" "Maryland" "North Carolina" "South Carolina", "Louisiana")

for state in "${states[@]}"; do
    echo -ne "  [ VISIT ] Processing $state...             \r"
    sleep 0.06
done
echo -e "\n${GREEN}Route Integrity Comfirmed: 49/49 States Logged.${NC}"
echo ""

# --- Closing ---
typewriter "Technology should meet people where they are."
typewriter "I went to find them."
# typewriter "Let's connect."
echo ""
echo -e "${CYAN}>>> Welcome to SpiritualTech.${NC}"
echo -e "${CYAN}>>> [SYSTEM READY FOR INTERVIEW]${NC}"
echo ""
blink_wait 5

